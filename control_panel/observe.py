"""Read-only, bounded Pi observation summaries. No service calls."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import time


class Window:
    """A full duration needs both boundary samples plus every intervening minute."""

    def __init__(self, hours, end):
        self.start = end - hours * 3600
        self.end = end
        self.host_samples = self.bot_samples = self.ready = self.observed = 0
        self.swap = self.swap_samples = 0
        self.available = self.peak = None
        self.segments = self.changes = 0
        self.first = self.last = self.identity = None
        self.baseline = self.current = {}

    def add(self, stamp, row):
        if stamp < self.start:
            return
        # Keep the starting boundary for differences without counting it twice.
        if stamp > self.start:
            self.host_samples += 1
            host = row['host']
            if 'swap_out' in host:
                self.swap_samples += 1
                self.swap += host['swap_out'] > 0
            if self.available is None or host['available'] < self.available:
                self.available = host['available']
        bot = row.get('bot')
        if not bot or not bot.get('id'):
            return
        if stamp > self.start:
            self.bot_samples += 1
            if 'ready' in bot:
                self.observed += 1
                self.ready += bot['ready'] is True
            if self.peak is None or bot['rss'] > self.peak:
                self.peak = bot['rss']
        if self.identity != bot['id'] or stamp != self.last + 60:
            if self.identity is not None and self.identity != bot['id']:
                self.changes += 1
            self.segments += 1
            self.first = stamp
            self.baseline = bot
        self.last = stamp
        self.current = bot
        self.identity = bot['id']

    def report(self, now):
        expected = (self.end-self.start)//60
        complete = (self.first == self.start and self.last == self.end and
                    self.bot_samples == expected and now-self.end <= 90)
        changes = {key:round(self.current[key]-self.baseline[key], 2)
                   for key in ('rss','uss','pss','tasks','threads','fds','names','messages')
                   if key in self.current and key in self.baseline and self.last != self.first}
        return dict(expected=expected, host_samples=self.host_samples, bot_samples=self.bot_samples,
                    uninterrupted=complete, segments=self.segments, process_changes=self.changes,
                    minimum_available_mib=self.available, peak_bot_mib=self.peak,
                    last_bot_sample=self.last, ready_samples=self.ready, heartbeat_samples=self.observed,
                    latest_segment_change_mib=changes.get('rss'), latest_segment_changes=changes,
                    latest_segment_hours=round((self.last-self.first)/3600, 2) if self.first is not None else None,
                    swap_out_samples=self.swap if self.swap_samples else None,
                    swap_counter_samples=self.swap_samples)


def observations(path, now):
    end = int(now//60)*60
    windows = {f'{hours}h':Window(hours,end) for hours in (24,72,168)}
    future = False
    if path.is_file():
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=2)) as db:
            latest = db.execute('SELECT max(t) FROM points WHERE step=60 AND t<=?',(end,)).fetchone()[0]
            if latest == end-60 and now-latest<=90:
                # Allow for the five-second sample loop at a minute boundary.
                end = latest
                windows = {f'{hours}h':Window(hours,end) for hours in (24,72,168)}
            future = db.execute('SELECT 1 FROM points WHERE step=60 AND t>? LIMIT 1',(end,)).fetchone() is not None
            cursor = windows['168h'].start
            # Release the SQLite reader between batches to let the sampler commit.
            while cursor <= end:
                rows = db.execute('SELECT t,body FROM points WHERE step=60 AND t BETWEEN ? AND ? '
                                  'ORDER BY t LIMIT 128',(cursor,end)).fetchall()
                if not rows:
                    break
                for stamp, body in rows:
                    if stamp%60:
                        continue
                    row = json.loads(body)
                    for window in windows.values():
                        window.add(stamp,row)
                cursor = rows[-1][0]+1
    return dict(database_bytes=path.stat().st_size if path.exists() else 0,checked_at=now,
                future_samples_excluded=future,windows={k:v.report(now) for k,v in windows.items()})


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--environment',choices=('test','production'),default='production')
    args=parser.parse_args()
    path=Path(__file__).parent/'data'/args.environment/'resources.db'
    if not path.exists():
        raise SystemExit('No samples yet. Start the updated panel first.')
    print(json.dumps(observations(path,time.time()),indent=2))
