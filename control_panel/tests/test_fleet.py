"""Offline fixtures only. No supervisor, game, Discord login or Pi required."""
import asyncio
import json
import sqlite3
import subprocess
from contextlib import closing
from control_panel.observe import observations
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch

from aiohttp import web
from control_panel.resources import Resources, DAY, trends
from control_panel.maintenance import DEFAULT, SG, Maintenance, blocked, next_slot, validate
from control_panel.vitals import Profile
from control_panel.supervisor import Supervisor


def healthy(now):
    return dict(ownership='owned', state='Healthy', last_seen=now, uptime_seconds=72000,
                heartbeat=dict(ready=True, tasks=[], counts=dict(commands=0,jobs=0)))


class History(unittest.TestCase):
    def test_tiers(self):
        with TemporaryDirectory() as folder:
            history = Resources(Path(folder))
            now = 20000*DAY
            for age in (100,45,15,5,0):
                history.record(now-age*DAY,dict(host=dict(total=1024)),1024)
            for days, step, count in ((7,60,2),(30,300,3),(90,3600,4)):
                result = history.query(now-days*DAY,now,now)
                self.assertEqual(len(result['points']),count)
                self.assertEqual(result['step']%step,0)

    def test_observation_windows(self):
        with TemporaryDirectory() as folder:
            resources = Resources(Path(folder))
            now = 20000*DAY
            start = now-DAY
            def point(rss, identity='first', ready=True):
                return dict(host=dict(available=1024),bot=dict(id=identity,rss=rss,ready=ready))
            resources.record(start,point(300),1024)
            with closing(sqlite3.connect(resources.path)) as db:
                db.executemany('INSERT INTO points VALUES(60,?,?)',
                    ((start+i*60,json.dumps(point(300+i,ready=i!=3))) for i in range(1,1441)))
                db.commit()
                result=observations(resources.path,now+62)['windows']
                self.assertTrue(result['24h']['uninterrupted'])
                self.assertEqual(result['24h']['ready_samples'],1439)
                self.assertEqual(result['24h']['latest_segment_change_mib'],1440)
                self.assertIsNone(result['24h']['swap_out_samples'])
                self.assertFalse(result['72h']['uninterrupted'])
                self.assertFalse(observations(resources.path,now+95)['windows']['24h']['uninterrupted'])
                db.execute('DELETE FROM points WHERE step=60 AND t=?',(now-120,))
                db.execute('INSERT INTO points VALUES(60,?,?)',(now+60,json.dumps(point(9999))))
                db.commit()
                report=observations(resources.path,now)
                self.assertTrue(report['future_samples_excluded'])
                day=report['windows']['24h']
                self.assertFalse(day['uninterrupted'])
                self.assertEqual(day['peak_bot_mib'],1740)
                self.assertEqual(day['latest_segment_change_mib'],1)
                db.execute('INSERT INTO points VALUES(60,?,?)',(now-120,json.dumps(point(10,'second'))))
                db.commit()
                day=observations(resources.path,now)['windows']['24h']
                self.assertEqual(day['process_changes'],2)
                self.assertFalse(day['uninterrupted'])

    def test_sample_self(self):
        with TemporaryDirectory() as folder:
            history = Resources(Path(folder))
            history.collect({},time.time(),1024)
            self.assertGreater(history.live['panel']['rss'],0)
            self.assertIn('available',history.live['host'])
            self.assertNotIn('bot',history.live)

    def test_growth_resets(self):
        rows = [(i*60,dict(id='one',rss=100+i,age=1800+60*i,tasks=i)) for i in range(1441)]
        result = trends(rows,2048)
        self.assertEqual(result['24h'],1440)
        self.assertEqual(result['mib_hour'],60)
        self.assertTrue(result['tasks_growing'])
        self.assertNotIn('1h',trends(rows[:-4]+rows[-1:],2048))
        rows[-1][1]['id']='another'
        self.assertNotIn('1h',trends(rows,2048))
        rows[-1][1]['age']=10
        self.assertFalse(trends(rows,2048))


class Policy(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.p=Maintenance(self.root)
        self.now=time.time()
        self.bot=healthy(self.now)
        self.panel=NS(environment='production',hostname='pi',busy=False,owner='fixture',
            status=dict(services=dict(bot=self.bot),sampled_at=self.now),
            workspace=NS(action_active=False,api_active=False),
            supervisor=NS(guard=asyncio.Lock(),identities={'bot':'instance'},action=AsyncMock()),
            devices=NS(backup_busy=False,snapshot=AsyncMock()), resources=NS(live={},error=None))

    async def test_opt_in_and_confirmation(self):
        self.assertFalse(any(self.p.cfg[k] for k in ('memory','recover','backup','notify')))
        self.assertIsNone(self.p.state['next'])
        body=dict(action='settings',settings=dict(DEFAULT,schedule='daily'))
        with self.assertRaises(web.HTTPBadRequest):
            await self.p.change(self.panel,body)
        await self.p.change(self.panel,dict(body,confirmation='pi production'))
        loaded=Maintenance(self.root)
        self.assertGreater(loaded.state['next'],self.now)
        with self.assertRaises(ValueError):
            validate(dict(DEFAULT,critical=32))
        with self.assertRaises(ValueError):
            validate(dict(DEFAULT,recover=1))

    async def test_time(self):
        friday=datetime(2026,12,11,4,0,tzinfo=SG).timestamp()
        self.assertEqual(next_slot(dict(DEFAULT,schedule='weekdays'),friday),friday+3*DAY)
        self.assertEqual(next_slot(dict(DEFAULT,schedule='interval'),friday),friday+DAY)

    async def test_work(self):
        b=self.bot
        b['heartbeat']['tasks']=[dict(periodic_seconds=10,next_run=self.now+1)]
        self.assertFalse(blocked(b,self.now,12))
        b['heartbeat']['tasks'][0]['periodic_seconds']=0
        self.assertTrue(blocked(b,self.now,12))
        b['heartbeat']['tasks']=[]
        b['heartbeat']['counts']['commands']=1
        self.assertTrue(blocked(b,self.now,12))
        b['heartbeat']['counts']['commands']=0
        self.assertTrue(blocked(b,self.now+16,12))
        b['ownership']='external'
        self.assertTrue(blocked(b,self.now,12))

    async def test_recovery_and_limit(self):
        self.p.cfg['recover']=True
        self.bot.update(state='Stopped',ownership='none',expected_running=False,exit_code=1)
        await self.p.tick(self.panel,self.now)
        self.assertIsNone(self.p.pending)
        self.bot['expected_running']=True
        await self.p.tick(self.panel,self.now)
        self.assertEqual(self.p.pending['due'],self.now+30)
        self.bot['ownership']='external'
        await self.p.tick(self.panel,self.now)
        self.assertIsNone(self.p.pending)
        for i in range(2):
            self.p.event('crash','started',attempt=str(i))
        self.bot['ownership']='none'
        await self.p.tick(self.panel,self.now)
        self.assertIn('limit',self.p.reason)
        self.panel.supervisor.action.assert_not_called()

    async def test_busy_skip(self):
        self.p.cfg['schedule']='daily'
        self.p.state['next']=self.now
        await self.p.tick(self.panel,self.now)
        self.panel.devices.backup_busy=True
        self.panel.status['sampled_at']=self.now+61
        await self.p.tick(self.panel,self.now+61)
        self.assertEqual(self.p.reason,'Panel busy')
        await self.p.change(self.panel,dict(action='skip',confirmation='pi production'))
        self.assertIsNone(self.p.pending)
        self.panel.supervisor.action.assert_not_called()

    async def test_sustained(self):
        live={'bot':dict(id='one',rss=1200)}
        for i in range(0,900,5):
            self.p.evaluate(live,self.now+i,{})
        self.assertFalse(self.p.alerts)
        self.p.evaluate(live,self.now+900,{})
        self.assertIn('Bot critical',self.p.alerts)
        self.p.evaluate(live,self.now+925,{})
        self.assertFalse(self.p.alerts)

    def fixture_supervisor(self):
        # Keep the real service lock, preflight, stop and readiness path.
        sup=self.panel.supervisor=Supervisor.__new__(Supervisor)
        sup.guard=asyncio.Lock()
        sup.expected_running={'bot'}
        sup.identities={'bot':'instance'}
        old=Mock(pid=9)
        old.poll.return_value=None
        old.stdin.closed=False
        sup.children={'bot':old}
        sup.states=AsyncMock(return_value={'bot':self.bot})
        sup.matches_process=lambda name,pid,instance:pid==sup.children[name].pid and instance==sup.identities[name]
        sup.handles={'bot':Mock()}
        sup.readers={}
        sup.lock=None
        self.panel.running_versions=dict(runtime_id='v1',asset_version='a1')
        self.panel.heartbeats={'bot':dict(time=self.now,data=self.bot['heartbeat'],pid=9,instance='instance')}
        def spawn(name):
            sup.children[name]=NS(pid=10,poll=lambda:None)
            sup.identities[name]='new'
            sup.expected_running.add(name)
        sup.start=AsyncMock(side_effect=spawn)
        return sup,old

    async def test_ready_exact_child(self):
        for identity in ('instance','new'):
            sup,old=self.fixture_supervisor()
            old.poll.return_value=1
            self.bot.update(ownership='none',state='Stopped')
            self.p.cfg['recover']=True
            pending=dict(reason='crash',instance='instance',expires=self.now+60)
            async def beat(_):
                self.panel.heartbeats['bot']=dict(time=time.time(),data={'ready':True},pid=10,instance=identity)
            with patch('control_panel.maintenance.asyncio.sleep',new=beat), patch(
                    'control_panel.maintenance.versions',return_value=self.panel.running_versions):
                if identity=='instance':
                    with self.assertRaisesRegex(RuntimeError,'timeout'):
                        await self.p.execute(self.panel,pending)
                else:
                    self.assertIn('connected',await self.p.execute(self.panel,pending))
            sup.start.assert_awaited_once_with('bot')
            old.stdin.write.assert_not_called()

    async def test_restart_after_final_probe(self):
        for case in ('busy','no pipe','manual stop','changed release','memory cleared','success'):
            with self.subTest(case=case):
                self.bot=healthy(self.now)
                sup,old=self.fixture_supervisor()
                async def probe():
                    self.assertTrue(sup.guard.locked())
                    if case=='busy':
                        self.bot['heartbeat']['counts']['jobs']=1
                    if case=='manual stop':
                        sup.expected_running.clear()
                    if case=='no pipe':
                        old.stdin=None
                    return {'bot':self.bot}
                sup.states.side_effect=probe
                disk=dict(self.panel.running_versions)
                if case=='changed release':
                    disk['asset_version']='a2'
                async def beat(_):
                    self.panel.heartbeats['bot']=dict(time=time.time(),data={'ready':True},pid=10,instance='new')
                reason='memory' if case=='memory cleared' else 'schedule'
                pending=dict(reason=reason,instance='instance',expires=self.now+60)
                with patch('control_panel.maintenance.asyncio.sleep',new=beat), patch(
                        'control_panel.maintenance.versions',return_value=disk):
                    if case=='success':
                        await self.p.execute(self.panel,pending)
                        old.stdin.write.assert_called_once()
                        sup.start.assert_awaited_once_with('bot')
                    else:
                        with self.assertRaises(RuntimeError):
                            await self.p.execute(self.panel,pending)
                        if old.stdin is not None:
                            old.stdin.write.assert_not_called()
                        sup.start.assert_not_awaited()
                old.send_signal.assert_not_called()
                old.kill.assert_not_called()
                old.terminate.assert_not_called()

    async def test_graceful_timeout_never_forces_exit(self):
        sup,old=self.fixture_supervisor()
        old.wait.side_effect=subprocess.TimeoutExpired('fixture',10)
        with self.assertRaisesRegex(RuntimeError,'forced termination refused'):
            await sup.stop('bot',graceful_only=True)
        old.stdin.write.assert_called_once()
        old.send_signal.assert_not_called()
        old.kill.assert_not_called()
        old.terminate.assert_not_called()
        self.assertIn('bot',sup.expected_running)

    async def test_failed_start_budget_survives_reload(self):
        from control_panel.server import Panel
        sup,old=self.fixture_supervisor()
        old.poll.return_value=1
        sup.start.side_effect=RuntimeError('Simulated startup failure')
        self.bot.update(ownership='none',state='Stopped',expected_running=True,exit_code=1)
        self.p.cfg.update(recover=True,limit=1)
        self.panel.db=AsyncMock()
        self.panel.operation=Panel.operation.__get__(self.panel)
        self.panel.operation_records={}
        self.panel.publish=Mock()
        self.panel.status['sampled_at']=self.now-30
        await self.p.tick(self.panel,self.now-30)
        self.assertEqual(self.p.pending['due'],self.now)
        self.panel.status['sampled_at']=self.now
        with patch('control_panel.maintenance.versions',return_value=self.panel.running_versions):
            await self.p.tick(self.panel,self.now)
            self.assertTrue(self.panel.busy)
            await self.panel.operation_task
        self.assertFalse(self.panel.busy)
        sup.start.assert_awaited_once()
        self.assertEqual(next(iter(self.panel.operation_records.values()))['state'],'failed')
        reloaded=Maintenance(self.root)
        await reloaded.tick(self.panel,self.now+5)
        self.assertIn('limit',reloaded.reason)
        self.assertIsNone(reloaded.pending)
        self.panel.status['sampled_at']=self.now+DAY+10
        await reloaded.tick(self.panel,self.now+DAY+10)
        self.assertEqual(reloaded.pending['reason'],'crash')

    async def test_manual_stop_cancels_countdown(self):
        self.p.cfg['schedule']='daily'
        self.p.state['next']=self.now
        await self.p.tick(self.panel,self.now)
        self.assertTrue(self.p.pending)
        self.bot.update(state='Stopped',ownership='none',expected_running=False)
        await self.p.tick(self.panel,self.now+5)
        self.assertIsNone(self.p.pending)
        self.panel.supervisor.action.assert_not_called()

    async def test_missing_workload_or_future_heartbeat_blocks(self):
        self.bot['heartbeat']['counts']={}
        self.assertTrue(blocked(self.bot,self.now,12))
        self.assertTrue(blocked(healthy(self.now+60),self.now,12))

    async def test_backup_once(self):
        self.p.cfg['backup']=True
        now=datetime(2026,12,12,3,4,tzinfo=SG).timestamp()
        self.panel.status['sampled_at']=now
        for _ in range(2):
            await self.p.tick(self.panel,now)
        self.panel.devices.snapshot.assert_awaited_once()

    async def test_pause_and_deployment(self):
        self.p.cfg.update(schedule='daily',paused=True)
        self.p.state['next']=self.now
        await self.p.tick(self.panel,self.now)
        self.assertFalse(self.p.pending)
        self.p.cfg['paused']=False
        self.panel.status['versions']={'restart_required':True}
        await self.p.tick(self.panel,self.now)
        self.assertFalse(self.p.pending)
        self.assertGreater(self.p.state['next'],self.now)

    async def test_notification_quiet_and_cooldown(self):
        self.p.cfg['notify']=True
        self.p.alerts=['Bot critical']
        for hour in (2,8):
            now=datetime(2026,12,12,hour,4,tzinfo=SG).timestamp()
            self.panel.status['sampled_at']=now
            await self.p.tick(self.panel,now)
            self.assertEqual(self.p.notice,'alert' if hour==8 else None)
        self.p.notice=None
        self.p.alerts=[]
        await self.p.tick(self.panel,now+5)
        self.assertIsNone(self.p.notice)

    async def test_bot_heartbeat(self):
        from control_panel import telemetry
        from discord.ext import tasks
        class Fixture:
            @tasks.loop(seconds=10)
            async def poll(self):
                pass
        bot=NS(is_ready=lambda:True,latency=0.1,panel_ready=True,cogs={'fixture':Fixture()},
               persistent_views=[],guilds=[],cached_messages=[])
        with patch('control_panel.version.versions',return_value={}), patch.object(telemetry,'emit') as emit:
            with patch('asyncio.sleep',new=AsyncMock(side_effect=asyncio.CancelledError)):
                with self.assertRaises(asyncio.CancelledError):
                    await telemetry.heartbeat(bot)
        data=emit.call_args.args[1]
        self.assertTrue(data['ready'])
        self.assertEqual(data['tasks'][0]['periodic_seconds'],10)
        self.assertIn('commands',data['counts'])

    async def test_profile(self):
        import tracemalloc
        if tracemalloc.is_tracing():
            self.skipTest('Existing profiler')
        profile=Profile()
        await profile.run(0)
        self.assertFalse(tracemalloc.is_tracing())
        self.assertEqual(profile.result['state'],'Finished')
        for item in profile.result['sites']:
            self.assertEqual(set(item),{'file','line','kib'})
