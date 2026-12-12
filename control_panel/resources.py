"""Dedicated bounded resource history. All process and database work runs off-loop."""
from contextlib import closing, suppress
from collections import deque
import json
import os
import shutil
import sqlite3
import subprocess
import time
import psutil

MIB = 1048576
DAY = 86400
TIERS = ((60, 7), (300, 30), (3600, 90))
COUNTERS = frozenset('tasks members messages views guilds cogs queue lag_ms commands jobs names tracked_views interactions gc_collections'.split())


def trends(rows, critical):
    """Never compare across a boot, a telemetry gap or the first 15 minutes."""
    if not rows:
        return {}
    end, last = rows[-1]
    recent = []
    previous = end
    for stamp, point in reversed(rows):
        if previous - stamp > 100 or point.get('id') != last.get('id') or point.get('age', 0) < 900:
            break
        recent.append((stamp, point))
        previous = stamp
    if not recent:
        return {}
    result = dict(baseline=recent[-1][1]['rss'], peak=max(p['rss'] for _, p in recent))
    for hours in (1, 6, 24):
        old = next((p for t, p in recent if end-t >= hours*3600), None)
        if old:
            result[str(hours)+'h'] = round(last['rss']-old['rss'], 2)
    if len(recent) >= 181:
        # Hourly means reduce noise from short-lived rendering and API bursts.
        for key in ('rss', 'threads', 'fds', 'tasks'):
            values = [p.get(key) for _, p in recent[:180]]
            if None in values:
                continue
            a, b, c = [sum(values[i:i+60])/60 for i in (0, 60, 120)]
            if min(a-b, b-c) >= (8 if key == 'rss' else 2):
                result[key+'_growing'] = True
                if key == 'rss':
                    result['mib_hour'] = round((a-c)/2, 2)
                    result['hours_left'] = round(max(0, critical-last[key])*2/(a-c), 1)
    return result


class Resources:
    def __init__(self, directory):
        self.path = directory/'resources.db'
        self.procs = {}
        self.previous = None
        self.full = {}
        self.minute = None
        self.recent = deque(maxlen=1441)
        self.trend = {}
        self.throttle = None
        self.live = {}
        self.error = None

    def process(self, name, pid, deep):
        proc = self.procs.get(name)
        if proc is None or proc.pid != pid or not proc.is_running():
            proc = self.procs[name] = psutil.Process(pid)
            self.full.pop(name, None)
            deep = True
        with proc.oneshot():
            born = proc.create_time()
            row = dict(id=f'{pid}-{born}', pid=pid, age=int(time.time()-born),
                       rss=round(proc.memory_info().rss/MIB, 2), cpu=proc.cpu_percent(),
                       threads=proc.num_threads())
            with suppress(psutil.Error, AttributeError):
                row['fds'] = proc.num_fds() if hasattr(proc, 'num_fds') else proc.num_handles()
        if deep:
            extra = self.full[name] = {}
            with suppress(psutil.Error, AttributeError, OSError):
                info = proc.memory_full_info()
                for key in ('uss', 'pss'):
                    if hasattr(info, key):
                        extra[key] = round(getattr(info, key)/MIB, 2)
            with suppress(psutil.Error):
                children = proc.children(recursive=True)
                extra['children'] = len(children)
                extra['child_rss'] = round(sum(p.memory_info().rss for p in children)/MIB, 2)
        return dict(row, **self.full.get(name, {}))

    def collect(self, services, now, critical):
        minute = int(now)//60*60
        deep = minute != self.minute
        ram = psutil.virtual_memory()
        disk = psutil.disk_usage(str(self.path.parent))
        host = dict(available=round(ram.available/MIB), total=round(ram.total/MIB),
                    free_gib=round(disk.free/1024**3, 2), disk_pct=disk.percent,
                    uptime=int(now-psutil.boot_time()), cores=psutil.cpu_percent(percpu=True))
        if hasattr(ram, 'cached'):
            host['cached'] = round(ram.cached/MIB)
        counters = {}
        with suppress(OSError, AttributeError, RuntimeError, psutil.Error):
            swap = psutil.swap_memory()
            host.update(swap=round(swap.used/MIB), swap_total=round(swap.total/MIB))
            counters.update(swap_in=swap.sin, swap_out=swap.sout)
        with suppress(OSError, AttributeError, RuntimeError):
            net = psutil.net_io_counters()
            counters.update(rx=net.bytes_recv, tx=net.bytes_sent)
            io = psutil.disk_io_counters()
            counters.update(read=io.read_bytes, write=io.write_bytes)
        if self.previous and now > self.previous[0]:
            t, old = self.previous
            for k, value in counters.items():
                if k in old and value >= old[k]:
                    host[k] = round((value-old[k])/(now-t)/1024, 2)
        self.previous = now, counters
        if deep and shutil.which('vcgencmd'):
            self.throttle = None
            with suppress(OSError, subprocess.SubprocessError, ValueError):
                flags = int(subprocess.check_output(['vcgencmd','get_throttled'], timeout=1).split(b'=')[-1], 16)
                self.throttle = dict(undervoltage=bool(flags & 1), throttled=bool(flags & 4),
                                     previous=bool(flags & 0x50000))
        host['power'] = self.throttle
        live = {'host':host}
        for name, service in dict(services, panel=dict(ownership='owned',pid=os.getpid())).items():
            if service.get('ownership') == 'owned' and service.get('pid'):
                with suppress(psutil.Error, OSError):
                    live[name] = self.process(name, service['pid'], deep)
        if 'bot' in live and 0 <= now-(services['bot'].get('last_seen') or 0) <= 15:
            beat = services['bot'].get('heartbeat') or {}
            if type(beat.get('ready')) is bool:
                live['bot']['ready'] = beat['ready']
            live['bot'].update({k:v for k,v in beat.get('counts',{}).items()
                                if k in COUNTERS and type(v) in (int,float) and 0<=v<1e15})
        if self.live.get('bot',{}).get('id')!=live.get('bot',{}).get('id'):
            self.trend = {}
        self.live = live
        if deep:
            self.record(minute, live, critical)
            self.minute = minute
        self.error = None

    def record(self, stamp, live, critical):
        with closing(sqlite3.connect(self.path, timeout=2)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS points(step INTEGER,t INTEGER,body TEXT,PRIMARY KEY(step,t)) WITHOUT ROWID')
            body = json.dumps(live, separators=(',', ':'), allow_nan=False)
            for step, days in TIERS:
                # Last observation per bucket, without interpolating missing samples.
                db.execute('INSERT OR REPLACE INTO points VALUES(?,?,?)', (step, stamp//step*step, body))
                db.execute('DELETE FROM points WHERE step=? AND t<?', (step, stamp-days*DAY))
            if not self.recent or stamp<=self.recent[-1][0]:
                self.recent.clear()
                self.recent.extend((t,json.loads(b).get('bot',{})) for t,b in db.execute(
                    'SELECT t,body FROM points WHERE step=60 AND t BETWEEN ? AND ? ORDER BY t',(stamp-DAY,stamp)))
            else:
                self.recent.append((stamp,live.get('bot',{})))
            self.trend = trends(self.recent, critical)

    def query(self, start, end, now):
        step = next((s for s,d in TIERS if now-start <= d*DAY and (end-start)/s <= 3000),3600)
        stride = max(1, int((end-start)/step/480)+1)
        items = []
        if self.path.exists():
            with closing(sqlite3.connect(self.path.as_uri()+'?mode=ro',uri=True,timeout=2)) as db:
                for stamp, body in db.execute('SELECT t,body FROM points WHERE step=? AND t BETWEEN ? AND ? ORDER BY t',
                                              (step,start,end)):
                    bucket = stamp//(step*stride)
                    if items and items[-1][0]//(step*stride) == bucket:
                        items.pop()
                    items.append((stamp, body))
        return dict(step=step*stride, start=start, end=end, points=[(t,json.loads(b)) for t,b in items])
