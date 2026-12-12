"""Synthetic 90-day range checks and local sampler costs. Never touches panel data."""
import json
from pathlib import Path
import sqlite3
import tempfile
import time
from contextlib import closing
from control_panel.resources import Resources, TIERS, DAY
from control_panel.observe import observations


def benchmark():
    with tempfile.TemporaryDirectory() as temp:
        history = Resources(Path(temp))
        now = int(time.time()//60)*60
        start = time.perf_counter()
        history.collect({},now,1024)
        initial=time.perf_counter()-start
        record=history.live
        for name in ('bot','activity','tunnel'):
            record[name]=dict(record['panel'],id=name,rss=340,age=9000)
        record['bot'].update(tasks=80,commands=0,jobs=0,lag_ms=3,names=2000,members=2400)
        body=json.dumps(record,separators=(',',':'))
        with closing(sqlite3.connect(history.path)) as db,db:
            for step,days in TIERS:
                db.executemany('INSERT OR REPLACE INTO points VALUES (?,?,?)',
                    ((step,now//step*step-i*step,body) for i in range(days*DAY//step+1)))
        start=time.perf_counter()
        history.record(now,record,1024)
        write=time.perf_counter()-start
        start=time.perf_counter()
        result=observations(history.path,now)
        print('All observation windows ms',round((time.perf_counter()-start)*1000,1))
        assert result['windows']['168h']['uninterrupted']
        print('Synthetic database MiB',round(result['database_bytes']/1048576,2))
        print('First sample ms',round(initial*1000,1),'warm history load ms',round(write*1000,1))
        for days in (1,7,30,90):
            start=time.perf_counter()
            points=history.query(now-DAY*days,now,now)
            size=len(json.dumps(points))
            assert 0<len(points['points'])<=482
            print(days,'days',len(points['points']),'points',size,'bytes',round((time.perf_counter()-start)*1000,1),'ms')


if __name__=='__main__':
    benchmark()
