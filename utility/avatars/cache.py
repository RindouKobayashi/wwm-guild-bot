"""One writer per bot. Keep only compressed WebPs, batch popularity writes."""
import json
import math
import os
import re
import time
from collections import OrderedDict
from pathlib import Path

from .pack import digest, LIMIT

DAY = 86400
MIB = 1024**2


def atomic(path, data):
    temp = path.with_suffix('.tmp')
    temp.write_bytes(data)
    os.replace(temp, path)


def read_checked(path, sha, limit=LIMIT):
    try:
        with path.open('rb') as stream:
            data = stream.read(limit+1)
        if len(data)<=limit and data[8:12]==b'WEBP' and digest(data)==sha:
            return data
    except OSError:
        pass


def score(row, now):
    age = max(0,now-row['last'])/DAY
    return row['heat']*0.5**(age/3)*(1+min(row.get('cost',0),15))/math.sqrt(1+row.get('bytes',0)/MIB)


class Cache:
    def __init__(self, root, disk=512*MIB, ram=32*MIB):
        self.root, self.disk, self.ram = Path(root),disk,ram
        self.index = self.root/'index.json'
        self.memory = OrderedDict()
        self.rows = {}
        self.error = False
        self.dirty = False

    def load(self):
        self.root.mkdir(parents=True,exist_ok=True)
        if self.index.exists():
            try:
                saved = json.loads(self.index.read_bytes())
                for key,row in saved.items():
                    if re.fullmatch('[0-9a-f]{64}',key) and isinstance(row.get('spec'),dict):
                        score(row,time.time())
                        if not isinstance(row.get('uses'),int) or not 0<=row.get('bytes',0)<=LIMIT:
                            continue
                        self.rows[key] = row
            except (ValueError,TypeError,KeyError,AttributeError):
                self.error = True
        for f in self.root.glob('*.webp'):
            if f.stem not in self.rows:
                f.unlink(missing_ok=True)

    def touch(self, key, spec, weight=1):
        now = time.time()
        row = self.rows.setdefault(key,dict(spec=spec,heat=0,last=now,uses=0))
        if weight:
            row['heat'] = row['heat']*0.5**(max(0,now-row['last'])/(3*DAY))+weight
            row['last'] = now
            row['uses'] += 1
        self.dirty = True
        return row

    def remember(self,key,data):
        self.memory[key] = data
        self.memory.move_to_end(key)
        while sum(map(len,self.memory.values()))>self.ram:
            self.memory.popitem(last=False)

    def path(self,key):
        return self.root/(key+'.webp')

    def prune(self, unused=False):
        now = time.time()
        total = sum(row.get('bytes',0) for row in self.rows.values())
        remove = []
        for key,row in sorted(self.rows.items(),key=lambda x:(bool(x[1].get('pin')),score(x[1],now))):
            if (total>self.disk or len(self.rows)>2048 or
                    (not row.get('pin') and now-row['last']>(7 if unused else 30)*DAY)):
                total -= row.get('bytes',0)
                self.rows.pop(key)
                self.memory.pop(key,None)
                remove.append(self.path(key))
                self.dirty=True
        return remove

    def flush(self, remove, snapshot):
        for path in remove:
            path.unlink(missing_ok=True)
        atomic(self.index,snapshot)
