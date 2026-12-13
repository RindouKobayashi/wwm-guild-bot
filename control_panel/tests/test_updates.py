"""Bot updater checks with local fixture repos and simulated services only."""
import asyncio
import os
from pathlib import Path
import subprocess
import tempfile
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, patch

from aiohttp import web
from control_panel.updates import BotGit, BotUpdates, PREVIEW_REF, UpdateError


def git(cwd, *args):
    env = dict(os.environ, GIT_AUTHOR_NAME='Fixture', GIT_COMMITTER_NAME='Fixture',
               GIT_AUTHOR_EMAIL='fixture@invalid', GIT_COMMITTER_EMAIL='fixture@invalid')
    p = subprocess.run(['git','-c','core.hooksPath='+os.devnull,*args], cwd=cwd, env=env,
                       capture_output=True, text=True, check=True, timeout=15)
    return p.stdout.strip()


class GitUpdateTests(unittest.TestCase):
    def setUp(self):
        box = tempfile.TemporaryDirectory()
        self.addCleanup(box.cleanup)
        upstream, self.target = Path(box.name)/'upstream', Path(box.name)/'target'
        self.upstream = upstream
        upstream.mkdir()
        self.target.mkdir()
        git(upstream,'init','-b','dev')
        self.commit('cogs/example.py','value = 1\n','Initial')
        git(self.target,'clone','-b','dev',str(upstream),'.')
        self.before = git(self.target,'rev-parse','HEAD')
        self.git = BotGit(self.target,allow_local_fixture=True)

    def commit(self, path, contents, title):
        p = self.upstream/path
        p.parent.mkdir(parents=True,exist_ok=True)
        p.write_text(contents,encoding='utf-8')
        git(self.upstream,'add','--',path)
        git(self.upstream,'commit','-m',title)
        return git(self.upstream,'rev-parse','HEAD')

    def test_preview_leaves_worktree_unchanged_and_apply_uses_exact_revision(self):
        reviewed = self.commit('cogs/example.py','value = 2\n','Update bot')
        plan = self.git.preview()
        self.assertTrue(plan['can_apply'])
        self.assertEqual(plan['target'],reviewed)
        self.assertEqual(plan['files'],[dict(action='M',path='cogs/example.py',group='Bot')])
        self.assertEqual(git(self.target,'rev-parse','HEAD'),self.before)
        self.assertIn('value = 1',(self.target/'cogs/example.py').read_text())
        self.commit('cogs/example.py','value = 3\n','Not reviewed')
        self.assertEqual(self.git.apply(plan),reviewed)
        self.assertIn('value = 2',(self.target/'cogs/example.py').read_text())

    def test_refuses_dirty_and_changed_checkout(self):
        self.commit('cogs/example.py','value = 2\n','Update bot')
        plan = self.git.preview()
        (self.target/'untracked.txt').write_text('local',encoding='utf-8')
        with self.assertRaisesRegex(UpdateError,'Local changes'):
            self.git.preview()
        with self.assertRaisesRegex(UpdateError,'Local changes'):
            self.git.apply(plan)
        (self.target/'untracked.txt').unlink()
        git(self.target,'update-ref',PREVIEW_REF,self.before)
        with self.assertRaisesRegex(UpdateError,'checkout or preview changed'):
            self.git.apply(plan)

    def test_panel_shared_and_dependency_updates_are_never_applied(self):
        self.commit('cogs/example.py','value = 2\n','Update bot')
        self.commit('control_panel/server.py','pass\n','Panel changes')
        self.commit('requirements.txt','example\n','Dependencies')
        plan = self.git.preview()
        self.assertFalse(plan['can_apply'])
        self.assertEqual(plan['blockers'],['Control panel','Shared or deployment files'])
        with self.assertRaises(UpdateError):
            self.git.apply(plan)
        self.assertEqual(git(self.target,'rev-parse','HEAD'),self.before)

    def test_diverged_not_forced(self):
        self.commit('cogs/example.py','value = 2\n','Update upstream')
        (self.target/'cogs/example.py').write_text('value = 9\n',encoding='utf-8')
        git(self.target,'add','--','cogs/example.py')
        git(self.target,'commit','-m','Local change')
        with self.assertRaisesRegex(UpdateError,'ahead or has diverged'):
            self.git.preview()

    def test_unchanged_is_not_a_restart_approval(self):
        plan = self.git.preview()
        self.assertFalse(plan['can_apply'])
        self.assertEqual((plan['commits'],plan['files']),([],[]))
        with self.assertRaises(UpdateError):
            self.git.apply(plan)


class RestartTests(unittest.IsolatedAsyncioTestCase):
    def setup_runner(self, *, ready=True, same_version=True, exit_code=None):
        old, target = 'old-instance', 'b'*40
        before = {'runtime_id':'one','asset_version':'asset','revision':'a'*12}
        after = {'runtime_id':'two','asset_version':'asset','revision':target[:12]}
        local = {'ownership':'owned','state':'Healthy','uptime_seconds':1800}
        beat = dict(instance=old,pid=123,time=time.time(),data=dict(ready=True,connected=True,
                counts={'jobs':0,'commands':0},tasks=[]))
        sup = NS(identities={'bot':old},children={},matches_process=lambda service,pid,instance: (pid,instance) in ((123,old),(456,'new')))
        p = NS(supervisor=sup,workspace=NS(api_active=False,action_active=False),devices=NS(backup_busy=False),
               policy=NS(pending=None),heartbeats={'bot':beat},running_versions=before)
        async def action(service,verb,*,graceful_only,preflight):
            self.assertEqual((service,verb,graceful_only),('bot','restart',True))
            await preflight(local)
            sup.identities['bot']='new'
            sup.children['bot']=NS(poll=lambda:exit_code)
            p.heartbeats['bot']=dict(instance='new',pid=456,time=time.time(),
                data=dict(ready=ready,connected=True,version=after if same_version else before))
        sup.action=AsyncMock(side_effect=action)
        updater=BotUpdates(p)
        updater.git=NS(apply=lambda plan:target)
        return p,updater,dict(target=target,expires=time.time()+60),before,after

    async def test_success_needs_new_process_connected_at_exact_revision(self):
        p,up,q,before,after = self.setup_runner()
        with patch('control_panel.updates.versions',side_effect=[before,after]):
            result=await up.execute(q,wait_seconds=.2,poll_seconds=.01)
        self.assertIn('connected and reported ready',result)
        self.assertEqual(p.deployment_baseline,after)
        self.assertEqual(p.running_versions,before)

    async def test_mismatched_heartbeat_reports_pulled_but_not_verified(self):
        p,up,q,before,after = self.setup_runner(same_version=False)
        with patch('control_panel.updates.versions',return_value=before):
            with self.assertRaisesRegex(UpdateError,'Git updated.*bot was not verified'):
                await up.execute(q,wait_seconds=.04,poll_seconds=.005)
        self.assertFalse(hasattr(p,'deployment_baseline'))

    async def test_bot_exit_does_not_retry(self):
        p,up,q,before,after = self.setup_runner(exit_code=1)
        with patch('control_panel.updates.versions',return_value=before):
            with self.assertRaisesRegex(UpdateError,'Git updated.*bot exited'):
                await up.execute(q,wait_seconds=.2,poll_seconds=.01)
        p.supervisor.action.assert_awaited_once()

    async def test_busy_bot_refuses_before_git(self):
        p,up,q,_,_ = self.setup_runner()
        p.heartbeats['bot']['data']['counts']['jobs']=1
        with self.assertRaisesRegex(UpdateError,'Command or job active'):
            await up.execute(q,wait_seconds=.2,poll_seconds=.01)
        self.assertEqual(p.supervisor.identities['bot'],'old-instance')

    async def test_apply_requires_typed_confirmation_and_a_matching_preview(self):
        p,up,q,_,_ = self.setup_runner()
        p.hostname='fixture';p.environment='production';p.busy=False
        p.supervisor.guard=asyncio.Lock()
        up.enabled=True
        up.latest=dict(q,id='checked',can_apply=True)
        with self.assertRaises(web.HTTPBadRequest):
            await up.apply(NS(json=AsyncMock(return_value={'id':'checked','target':q['target']})))
        with self.assertRaises(web.HTTPConflict):
            await up.apply(NS(json=AsyncMock(return_value={'id':'checked','target':'other','confirmation':'fixture production'})))
