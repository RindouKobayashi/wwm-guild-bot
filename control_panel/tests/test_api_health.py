import sqlite3
import unittest
from contextlib import closing
from control_panel.api_health import recent_api_health

class ApiHealthTests(unittest.TestCase):
    def check(self, rows):
        with closing(sqlite3.connect(':memory:')) as db:
            db.execute('CREATE TABLE event_meta(seq,kind,time,source,outcome,timeouts)')
            db.executemany('INSERT INTO event_meta VALUES (?,\'request\',?,?,?,?)',
                [(i,*row) for i,row in enumerate(rows)])
            return recent_api_health(db, now=1000)

    def test_old_failure_ignored(self):
        self.assertEqual(self.check([(600,'bot','error',1),(999,'bot','success',0)])['state'],'Healthy')

    def test_excludes_non_game_telemetry(self):
        self.assertEqual(self.check([(999,'activity','error',1),(999,'api_tools_custom','error',1)])['state'],'Unknown')

    def test_isolated_error_then_recovery(self):
        old=[(990,'bot','error',1)]
        self.assertEqual(self.check(old)['state'],'Unknown')
        self.assertEqual(self.check(old+[(995,'bot','success',0)])['state'],'Healthy')

    def test_recent_burst_and_recovery(self):
        old=[(980+i,'bot','error',1) for i in range(3)]
        result=self.check(old)
        self.assertEqual((result['state'],result['recent_timeouts']),('Degraded',3))
        self.assertEqual(self.check(old+[(990+i,'bot','success',0) for i in range(3)])['state'],'Healthy')

    def test_intermittent_sustained_failures(self):
        rows=[(980+i,'bot','error' if i%2==0 else 'success',0) for i in range(6)]
        self.assertEqual(self.check(rows)['state'],'Degraded')
