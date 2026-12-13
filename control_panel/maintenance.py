"""Local policy state. Only the supervisor can start or stop a service."""
import asyncio
import json
import os
import time
import uuid
from datetime import datetime, timezone, timedelta
from aiohttp import web
from .resources import DAY
from .version import versions

SG = timezone(timedelta(hours=8))
DEFAULT = dict(schedule='off', hour=4, minute=0, interval=24, minimum=12,
               warn=750, critical=1024, sustained=15, memory=False,
               recover=False, limit=2, paused=False, backup=False,
               notify=False, quiet_start=23, quiet_end=7)
LIMITS = dict(hour=(0,23), minute=(0,59), interval=(1,168), minimum=(1,168),
              warn=(64,65535), critical=(65,65536), sustained=(5,180), limit=(1,6),
              quiet_start=(0,23), quiet_end=(0,23))


def validate(values):
    if not isinstance(values,dict) or values.keys()!=DEFAULT.keys():
        raise ValueError('Invalid settings')
    for key, value in values.items():
        if type(value) is not type(DEFAULT[key]):
            raise ValueError(key)
        if key in LIMITS and not LIMITS[key][0] <= value <= LIMITS[key][1]:
            raise ValueError(key)
    if values['schedule'] not in ('off','daily','weekdays','interval') or values['warn']>=values['critical']:
        raise ValueError('Invalid schedule or memory thresholds')
    return values.copy()


def next_slot(settings, now):
    mode = settings['schedule']
    if mode=='off':
        return None
    if mode=='interval':
        return now+settings['interval']*3600
    slot = datetime.fromtimestamp(now, SG).replace(hour=settings['hour'], minute=settings['minute'], second=0, microsecond=0)
    while slot.timestamp()<=now or (mode=='weekdays' and slot.weekday()>=5):
        slot += timedelta(days=1)
    return slot.timestamp()


def blocked(bot, now, minimum):
    beat = bot.get('heartbeat') or {}
    if bot.get('ownership')!='owned' or bot.get('state')!='Healthy' or not beat.get('ready'):
        return 'Waiting for an owned, ready bot'
    counts = beat.get('counts')
    if (not 0 <= now-(bot.get('last_seen') or 0) <= 15 or not isinstance(counts,dict)
            or not isinstance(beat.get('tasks'),list)
            or any(type(counts.get(k)) is not int or counts[k]<0 for k in ('jobs','commands'))):
        return 'Telemetry unavailable'
    if bot.get('uptime_seconds',0)<minimum*3600:
        return 'Minimum uptime'
    if beat['counts'].get('jobs') or beat['counts'].get('commands'):
        return 'Command or job active'
    for job in beat.get('tasks',[]):
        period = job.get('periodic_seconds') or 0
        protected = not period or period>=600
        if job.get('phase')=='running' or (protected and job.get('next_run') and -30<=job['next_run']-now<=180):
            return 'Job active or imminent'
    return ''


class Maintenance:
    def __init__(self, directory):
        self.path = directory/'maintenance.json'
        self.lock = asyncio.Lock()
        self.pending = None
        self.reason = ''
        self.error = None
        self.profile_at = 0
        self.notice = None
        self.timers = {}
        self.alerts = []
        self.identity = None
        self.last_sample = 0
        self.state = dict(settings=DEFAULT.copy(), events=[], next=None)
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding='utf8'))
                validate(data['settings'])
                if not isinstance(data['events'],list) or any(not isinstance(event,dict)
                        or type(event.get('at')) not in (float,int) for event in data['events']):
                    raise ValueError()
                self.state = data
            except (OSError, ValueError, TypeError, KeyError):
                self.error = 'Invalid maintenance state. Automation disabled until repaired.'

    @property
    def cfg(self):
        return self.state['settings']

    def snapshot(self):
        return dict(settings=self.cfg, next=self.state.get('next'), pending=self.pending,
                    reason=self.reason, alerts=self.alerts, error=self.error,
                    events=self.state['events'][-30:][::-1], profile_at=self.profile_at)

    def save(self):
        self.state['events'] = [e for e in self.state['events'] if e['at']>=time.time()-180*DAY][-2000:]
        tmp = self.path.with_suffix('.tmp')
        try:
            tmp.write_text(json.dumps(self.state, separators=(',',':')), encoding='utf8')
            os.replace(tmp, self.path)
        except OSError:
            self.error = 'Maintenance state write failed. Automation suspended.'
            raise

    def event(self, reason, result, **details):
        self.state['events'].append(dict(at=time.time(),reason=reason,result=result,**details))

    def evaluate(self, live, now, trend):
        bot = live.get('bot',{})
        if bot.get('id')!=self.identity or not 0<=now-self.last_sample<=20:
            self.timers.clear()
            self.identity = bot.get('id')
        self.last_sample = now
        host = live.get('host',{})
        available = 100*host.get('available',1)/max(1,host.get('total',1))
        checks = {'Bot warning':bot.get('rss',0)>=self.cfg['warn'],
                  'Bot critical':bot.get('rss',0)>=self.cfg['critical'],
                  'Host warning':available<15, 'Host critical':available<8,
                  'Swap activity':host.get('swap_out',0)>0}
        self.alerts = []
        for key, active in checks.items():
            if not active:
                self.timers.pop(key,None)
            elif now-self.timers.setdefault(key,now)>=self.cfg['sustained']*60:
                self.alerts.append(key)
        if trend.get('rss_growing'):
            self.alerts.append('Sustained growth')

    async def change(self, panel, body):
        if not isinstance(body,dict):
            raise web.HTTPBadRequest()
        if panel.environment=='production' and body.get('confirmation')!=panel.hostname+' production':
            raise web.HTTPBadRequest(text='Confirm the production host and environment.')
        async with self.lock:
            if self.error or panel.busy:
                raise web.HTTPConflict(text='Maintenance unavailable or operation in progress.')
            action = body.get('action')
            now = time.time()
            if action=='settings':
                cfg = validate(body.get('settings'))
                if cfg['notify']!=self.cfg['notify']:
                    self.notice = None
                    self.state.pop('notified',None)
                if cfg['paused']:
                    self.notice = None
                self.state.update(settings=cfg,next=next_slot(cfg,now))
                self.timers.clear()
                self.pending = None
            elif action=='profile':
                if now-self.profile_at<120 or not (panel.heartbeats.get('bot',{}).get('data') or {}).get('ready'):
                    raise web.HTTPConflict(text='Requires a ready bot and two minutes between profiles.')
                self.profile_at = now
            elif action=='skip':
                if self.pending:
                    if self.pending['reason']!='schedule':
                        self.state['snooze'] = now+3600
                    self.pending = None
                elif self.state.get('next'):
                    self.state['next'] = next_slot(self.cfg,self.state['next'])
                else:
                    raise web.HTTPConflict(text='Nothing scheduled.')
            elif action=='postpone' and self.pending:
                self.pending['due'] = now+900
                self.pending['expires'] = now+2700
            else:
                raise web.HTTPBadRequest(text='No matching pending action.')
            self.event(action,'saved')
            await asyncio.to_thread(self.save)
            return self.snapshot()

    def occupied(self, panel):
        return (panel.busy or panel.workspace.action_active or panel.workspace.api_active
                or panel.devices.backup_busy or panel.supervisor.guard.locked())

    async def tick(self, panel, now):
        if self.error or not panel.status or not 0<=now-panel.status.get('sampled_at',0)<=15 or panel.resources.error:
            return
        cfg = self.cfg
        state = self.state
        bot = panel.status['services'].get('bot',{})
        local = datetime.fromtimestamp(now, SG)
        self.reason = ''
        if cfg['paused']:
            self.notice = None
            self.reason = 'Maintenance paused'
            return
        dirty = False
        if cfg['notify'] and bool(self.alerts)!=state.get('notified',False):
            start, end = cfg['quiet_start'],cfg['quiet_end']
            quiet = start<=local.hour<end if start<=end else local.hour>=start or local.hour<end
            if not quiet and now-state.get('sent',0)>=3600 and (bot.get('heartbeat') or {}).get('ready'):
                self.notice = 'alert' if self.alerts else 'clear'
                state.update(notified=bool(self.alerts),sent=now)
                self.event('Owner notification', 'queued '+self.notice)
                dirty = True
        if cfg['backup'] and local.hour==3 and state.get('backup_day')!=str(local.date()) and not self.occupied(panel):
            state['backup_day'] = str(local.date())
            await asyncio.to_thread(self.save)
            try:
                await panel.devices.snapshot()
                self.event('Backup','verified')
            except Exception:
                self.event('Backup','failed · check sources, space and seven-snapshot limit')
            await asyncio.to_thread(self.save)
            return
        crashed = (cfg['recover'] and bot.get('expected_running') and bot.get('ownership')=='none'
                   and bot.get('exit_code') is not None and bot.get('state')=='Stopped')
        memory = cfg['memory'] and bot.get('ownership')=='owned' and 'Bot critical' in self.alerts
        due = state.get('next')
        scheduled = cfg['schedule']!='off' and due and now>=due
        if scheduled:
            state['next'] = next_slot(cfg,now)
            dirty = True
            if now-due>90 or self.pending or crashed:
                scheduled = False
                self.event('schedule','skipped · missed window or another action pending')
        if self.pending and ((self.pending['reason']!='crash' and bot.get('ownership')!='owned') or
                             (self.pending['reason']=='crash' and not crashed) or
                             (self.pending['reason']=='memory' and not memory) or
                             self.pending['instance']!=panel.supervisor.identities.get('bot')):
            self.event(self.pending['reason'],'cancelled · conditions changed')
            self.pending = None
            dirty = True
        if panel.status.get('versions',{}).get('restart_required'):
            self.reason = 'Deployment changed. Review and restart manually.'
            if scheduled or self.pending:
                self.event('automation','skipped · deployment changed')
                self.pending = None
                dirty = True
            if dirty:
                await asyncio.to_thread(self.save)
            return
        if scheduled and bot.get('ownership')!='owned':
            self.event('schedule','skipped · no managed bot running')
            scheduled = False
        if not self.pending and (scheduled or ((crashed or memory) and now>=state.get('snooze',0))):
            reason = 'crash' if crashed else 'schedule' if scheduled else 'memory'
            recent = [e for e in state['events'] if 'attempt' in e and e['at']>now-DAY]
            if len(recent)>=cfg['limit']:
                self.reason = '24-hour restart limit reached'
                if scheduled:
                    self.event('schedule','skipped · restart limit')
            else:
                delay = (30,120,600)[min(2,sum(e['reason']=='crash' for e in recent))] if crashed else 60
                self.pending = dict(reason=reason, due=now+delay, expires=now+delay+1800,
                                    instance=panel.supervisor.identities.get('bot'))
        if dirty:
            await asyncio.to_thread(self.save)
        pending = self.pending
        if not pending or now<pending['due']:
            return
        self.reason = 'Panel busy' if self.occupied(panel) else '' if pending['reason']=='crash' else blocked(bot,now,cfg['minimum'])
        if now>=pending['expires']:
            self.event(pending['reason'],'skipped · '+(self.reason or 'window elapsed'))
            self.pending = None
            state['snooze'] = now+3600
            await asyncio.to_thread(self.save)
        elif not self.reason:
            panel.busy = True
            self.pending = None
            record = dict(id=uuid.uuid4().hex,state='queued',started=now,environment=panel.environment,
                          identity='local policy',target='bot/'+pending['reason'],message='Checking readiness')
            self.event(pending['reason'],'started',attempt=record['id'],before=panel.resources.live.get('bot'))
            try:
                await asyncio.to_thread(self.save)
                await panel.db('operation',item=record)
                panel.operation_task = asyncio.create_task(panel.operation(record,lambda:self.execute(panel,pending)))
            except BaseException:
                panel.busy = False
                raise

    async def execute(self, panel, pending):
        reason = pending['reason']
        sup = panel.supervisor
        started = time.time()
        result = 'failed or interrupted'
        async def preflight(current):
            disk = await asyncio.to_thread(versions)
            verified = getattr(panel, 'deployment_baseline', panel.running_versions)
            if any(disk[k]!=verified[k] for k in ('runtime_id','asset_version')):
                raise RuntimeError('Deployment changed. Review it before restarting manually.')
            now = time.time()
            child = sup.children.get('bot')
            if (not pending['instance'] or sup.identities.get('bot')!=pending['instance']
                    or child is None or 'bot' not in sup.expected_running):
                raise RuntimeError('Bot ownership changed')
            if (self.error or self.cfg['paused'] or panel.resources.error
                    or not 0 <= now-panel.status.get('sampled_at',0) <= 15
                    or now >= pending['expires'] or panel.devices.backup_busy
                    or panel.workspace.action_active or panel.workspace.api_active):
                raise RuntimeError('Maintenance window or workload changed')
            if reason=='crash':
                if not self.cfg['recover'] or current.get('ownership')!='none' or child.poll() is None:
                    raise RuntimeError('Bot exit no longer confirmed')
                return
            if reason=='memory' and 'Bot critical' not in self.alerts:
                raise RuntimeError('Memory pressure cleared')
            beat = panel.heartbeats.get('bot') or {}
            bot = dict(current,last_seen=beat.get('time'),heartbeat=beat.get('data'))
            if (blocked(bot,now,self.cfg['minimum']) or child.poll() is not None
                    or not sup.matches_process('bot',beat.get('pid'),beat.get('instance'))):
                raise RuntimeError('Bot readiness or workload changed')

        try:
            await sup.action('bot','start' if reason=='crash' else 'restart',
                             graceful_only=True,preflight=preflight)
            replacement = sup.identities.get('bot')
            if not replacement or replacement==pending['instance']:
                raise RuntimeError('No replacement bot process was started')
            for _ in range(60):
                await asyncio.sleep(5)
                if sup.children['bot'].poll() is not None:
                    raise RuntimeError('Bot exited before readiness')
                beat = panel.heartbeats.get('bot') or {}
                now = time.time()
                if (beat.get('instance')==replacement and started<=beat.get('time',0)<=now
                        and now-beat['time']<=15 and beat['data'].get('ready')
                        and sup.matches_process('bot',beat['pid'],beat['instance'])):
                    result = 'ready'
                    return 'New bot connected and cogs loaded'
            raise RuntimeError('Readiness timeout after five minutes. Inspect bot logs.')
        finally:
            current = panel.resources.live.get('bot') or {}
            async with self.lock:
                self.event(reason,result,elapsed=round(time.time()-started,1),
                           after=current if current.get('pid')==getattr(sup.children.get('bot'),'pid',None) else None)
                await asyncio.to_thread(self.save)

    async def run(self,panel):
        while True:
            await asyncio.sleep(5)
            try:
                async with self.lock:
                    await self.tick(panel,time.time())
            except Exception:
                self.error = 'Policy evaluation failed. Automatic actions suspended.'
