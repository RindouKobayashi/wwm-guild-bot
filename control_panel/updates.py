"""Review one exact fast-forward and restart only the managed Discord bot."""
import asyncio
import os
from pathlib import Path
import re
import secrets
import subprocess
import time
import uuid

from aiohttp import web

from .maintenance import blocked
from .privacy import redact
from .supervisor import BOT
from .version import versions

PREVIEW_REF = 'refs/wwm-panel/bot-update-preview'
MAX_FILES = 200
MAX_COMMITS = 40


class UpdateError(RuntimeError):
    pass


def category(path):
    if path.startswith('control_panel/'):
        return 'Control panel'
    if path.startswith('activity/'):
        return 'Discord Activity'
    if path == 'guildbot.py' or (path.startswith('cogs/') and path.endswith('.py')):
        return 'Bot'
    if path.startswith('maintenance/checks/tests/') and path.endswith('.py'):
        return 'Offline tests'
    return 'Shared or deployment files'


class BotGit:
    def __init__(self, root=BOT, *, allow_local_fixture=False):
        self.root = Path(root).resolve()
        self.allow_local_fixture = allow_local_fixture

    def run(self, *args, can_fail=False, timeout=12):
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith('GIT_')}
        env.update(GIT_TERMINAL_PROMPT='0', GCM_INTERACTIVE='Never')
        opts = ['-c', 'protocol.ext.allow=never', '-c',
                'protocol.file.allow=' + ('always' if self.allow_local_fixture else 'never'), '-c','core.fsmonitor=false',
                '-c', 'core.hooksPath=' + os.devnull, '-c', 'maintenance.auto=false']
        try:
            p = subprocess.run(['git', *opts, *args], cwd=self.root, env=env,
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               timeout=timeout, check=False)
        except (OSError, subprocess.TimeoutExpired):
            raise UpdateError('Git was unavailable or timed out.') from None
        if len(p.stdout) > 512 * 1024:
            raise UpdateError('Git output is too large. Review the update from SSH.')
        if p.returncode:
            if can_fail and p.returncode == 1:
                return None
            raise UpdateError('Git could not complete ' + args[0] + '. Check the checkout or SSH credentials.')
        return p.stdout.decode('utf-8', 'replace')

    def current(self):
        if Path(self.run('rev-parse', '--show-toplevel').strip()).resolve() != self.root:
            raise UpdateError('This is not the bot checkout root.')
        ref = self.run('symbolic-ref', '--quiet', 'HEAD').strip()
        if not re.fullmatch(r'refs/heads/[A-Za-z0-9][A-Za-z0-9._/-]*', ref):
            raise UpdateError('Use a normal local branch before updating.')
        branch = ref.removeprefix('refs/heads/')
        remote = self.run('config', '--get', f'branch.{branch}.remote').strip()
        merge = self.run('config', '--get', f'branch.{branch}.merge').strip()
        if remote != 'origin' or not re.fullmatch(r'refs/heads/[A-Za-z0-9][A-Za-z0-9._/-]*', merge):
            raise UpdateError('The active branch must track an origin branch.')
        head = self.run('rev-parse', '--verify', 'HEAD^{commit}').strip()
        return branch, merge, head

    def clean(self):
        if self.run('status', '--porcelain=v1', '-z', '--untracked-files=all'):
            raise UpdateError('Local changes or untracked files are present. Review them on the Pi first.')
        for name in ('MERGE_HEAD', 'CHERRY_PICK_HEAD', 'REVERT_HEAD', 'rebase-apply', 'rebase-merge', 'sequencer', 'BISECT_START'):
            path = Path(self.run('rev-parse', '--git-path', name).strip())
            if (self.root / path).exists():
                raise UpdateError('A Git operation is already in progress. Finish it from SSH.')

    def preview(self):
        branch, merge, head = self.current()
        self.clean()
        remote_url = self.run('remote', 'get-url', 'origin').strip()
        if not self.allow_local_fixture and not (remote_url.startswith(('https://','ssh://'))
                                                 or re.fullmatch(r'[^ \r\n]+@[^ :\r\n]+:[^ \r\n]+', remote_url)):
            raise UpdateError('Use a configured HTTPS or SSH origin for panel updates.')
        # This changes Git's object store and one private ref, never the checkout.
        self.run('fetch', '--quiet', '--no-tags', '--no-recurse-submodules', 'origin',
                 '+' + merge + ':' + PREVIEW_REF, timeout=45)
        target = self.run('rev-parse', '--verify', PREVIEW_REF + '^{commit}').strip()
        if target != head and self.run('merge-base', '--is-ancestor', head, target, can_fail=True) is None:
            raise UpdateError('The local branch is ahead or has diverged. No update was applied.')
        raw = self.run('diff', '--no-ext-diff', '--no-textconv', '--raw', '--no-renames', '-z', head, target)
        bits = raw.split('\0')[:-1]
        if len(bits) % 2 or len(bits) // 2 > MAX_FILES:
            raise UpdateError('Too many changed files to review here. Use SSH.')
        files = []
        flags = set()
        for meta, path in zip(bits[::2], bits[1::2]):
            fields = meta.split()
            if len(fields) != 5:
                raise UpdateError('Unexpected Git diff format. Use SSH.')
            group = category(path)
            if group not in ('Bot', 'Offline tests') or any(m not in ('100644', '000000') for m in (fields[0][1:], fields[1])):
                flags.add(group if group not in ('Bot', 'Offline tests') else 'Unsupported file type or mode')
            files.append({'action': fields[-1], 'path': redact(path)[:240], 'group': group})
        total = int(self.run('rev-list', '--count', f'{head}..{target}'))
        if total > MAX_COMMITS:
            raise UpdateError('Too many incoming commits to review here. Use SSH.')
        commits = []
        for line in self.run('log', '--format=%h%x09%s', f'{head}..{target}').splitlines():
            revision, _, title = line.partition('\t')
            commits.append({'revision': revision, 'title': redact(title)[:200]})
        if len(commits) != total:
            raise UpdateError('Git history changed while preparing the review.')
        if files and not any(f['group'] == 'Bot' for f in files):
            flags.add('No bot runtime changes')
        return dict(branch=branch, tracked=merge.removeprefix('refs/heads/'), current=head, target=target,
                    files=files, commits=commits, blockers=sorted(flags), can_apply=bool(files and not flags))

    def apply(self, plan):
        self.clean()
        branch, merge, head = self.current()
        target = self.run('rev-parse', '--verify', PREVIEW_REF + '^{commit}').strip()
        if (not plan['can_apply'] or (branch, merge, head, target) !=
                (plan['branch'], 'refs/heads/' + plan['tracked'], plan['current'], plan['target'])
                or self.run('merge-base', '--is-ancestor', head, target, can_fail=True) is None):
            raise UpdateError('The checkout or preview changed. Check for updates again.')
        self.run('merge', '--ff-only', '--no-edit', '--no-verify', target, timeout=45)
        if self.current()[2] != target:
            raise UpdateError('Git did not reach the reviewed revision. Inspect the Pi checkout.')
        return target


class BotUpdates:
    def __init__(self, panel):
        self.panel = panel
        self.git = BotGit()
        self.latest = None
        self.enabled = os.getenv('WWM_PANEL_BOT_UPDATES') == '1'

    def busy(self):
        p = self.panel
        return (p.busy or p.devices.backup_busy or p.workspace.api_active or p.workspace.action_active
                or p.supervisor.guard.locked() or p.policy.pending is not None)

    async def preview(self, request):
        if not self.enabled:
            return web.json_response(dict(enabled=False))
        if self.busy():
            raise web.HTTPConflict(text='Wait for the current operation or pending maintenance.')
        p = self.panel
        p.busy = True
        self.latest = None
        try:
            plan = await asyncio.to_thread(self.git.preview)
            plan.update(id=secrets.token_urlsafe(24), expires=time.time()+600, enabled=True)
            self.latest = plan
            return web.json_response(plan)
        except UpdateError as exc:
            raise web.HTTPConflict(text=str(exc)) from None
        finally:
            p.busy = False

    async def apply(self, request):
        p = self.panel
        body = await request.json()
        if not self.enabled or self.busy():
            raise web.HTTPConflict(text='Updates are disabled or another operation is in progress.')
        if not isinstance(body, dict) or body.get('confirmation') != p.hostname + ' ' + p.environment:
            raise web.HTTPBadRequest(text='Confirm this host and environment.')
        q = self.latest
        if (not q or not q['can_apply'] or q['expires'] < time.time()
                or (body.get('id'), body.get('target')) != (q['id'], q['target'])):
            raise web.HTTPConflict(text='Review a fresh bot-only update before applying.')
        record = dict(id=uuid.uuid4().hex,state='queued',started=time.time(),environment=p.environment,
                      identity=p.owner,target='bot/update',message='Queued')
        p.busy = True
        self.latest = None
        try:
            await p.db('operation', item=record)
        except BaseException:
            p.busy = False
            raise
        p.operation_task = asyncio.create_task(p.operation(record, lambda: self.execute(q)))
        return web.json_response(record, status=202)

    async def execute(self, plan, *, wait_seconds=300, poll_seconds=5):
        p = self.panel
        sup = p.supervisor
        old = sup.identities.get('bot')
        started = time.time()
        written = False
        async def preflight(current):
            nonlocal written
            beat = p.heartbeats.get('bot') or {}
            now = time.time()
            issue = blocked(dict(current, last_seen=beat.get('time'), heartbeat=beat.get('data')), now, 0)
            if (issue or not old or old != sup.identities.get('bot') or p.devices.backup_busy
                    or p.workspace.api_active or p.workspace.action_active or p.policy.pending is not None
                    or plan['expires'] < now or not sup.matches_process('bot',beat.get('pid'),beat.get('instance'))):
                raise UpdateError(issue or 'Bot ownership or maintenance status changed. Check again.')
            baseline = getattr(p, 'deployment_baseline', p.running_versions)
            disk = await asyncio.to_thread(versions)
            if any(disk[k] != baseline[k] for k in ('runtime_id','asset_version')):
                raise UpdateError('The disk already differs from the last verified deployment; restart or review manually first.')
            await asyncio.to_thread(self.git.apply, plan)
            written = True

        try:
            await sup.action('bot','restart',graceful_only=True,preflight=preflight)
            replacement = sup.identities.get('bot')
            if not replacement or replacement == old:
                raise UpdateError('A new managed bot was not identified.')
            deadline = time.monotonic()+wait_seconds
            while time.monotonic() < deadline:
                child = sup.children.get('bot')
                if child is None or child.poll() is not None:
                    raise UpdateError('The new bot exited before reporting ready.')
                b = p.heartbeats.get('bot') or {}
                data = b.get('data') or {}
                now = time.time()
                version = (data.get('version') or {}).get('revision')
                if (b.get('instance') == replacement and started <= b.get('time',0) <= now
                        and now-b['time'] <= 15 and data.get('ready') and data.get('connected')
                        and isinstance(version,str) and len(version)>=12 and plan['target'].startswith(version)
                        and sup.matches_process('bot', b['pid'], b['instance'])):
                    disk = await asyncio.to_thread(versions)
                    if disk['revision'] != version or (data.get('version') or {}).get('runtime_id') != disk['runtime_id']:
                        raise UpdateError('The new heartbeat no longer matches the checked-out bot.')
                    p.deployment_baseline = disk
                    p.disk_versions = disk
                    return 'Updated to ' + plan['target'][:12] + '. The new bot connected and reported ready.'
                await asyncio.sleep(poll_seconds)
            raise UpdateError('The new bot did not report the reviewed revision and readiness within five minutes.')
        except Exception as exc:
            if written:
                detail = str(exc) if isinstance(exc, UpdateError) else 'The restart did not complete.'
                raise UpdateError('Git updated to ' + plan['target'][:12] + ', but the bot was not verified. '
                                  + detail + ' Check Services and logs; no automatic retry or rollback ran.') from None
            raise


def install_updates(app, panel):
    updates = BotUpdates(panel)
    app.router.add_post('/api/updates/preview', updates.preview)
    app.router.add_post('/api/updates/apply', updates.apply)
