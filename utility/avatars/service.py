"""Non-blocking avatar resolution shared by chat, profiles and the owner panel."""
import asyncio
import itertools
import json
import logging
import os
import sys
import time
from collections import Counter

try:
    import psutil
except ImportError:
    psutil = None

from .cache import Cache, atomic, read_checked, score
from .pack import equipped, ROOT, CATALOG, LIMIT, catalog, installed, normalize, variant, recipe, digest

log = logging.getLogger(__name__)
runtime = None


def local(head, body, override=False, limit=LIMIT):
    if head is None:
        return
    base = ROOT/'data/avatars'
    kinds = (['female','male'][body], 'shared') if body is not None else ('shared',)
    if override:
        paths = [base/'overrides'/f'{head}-{kind}' for kind in kinds]
    else:
        paths = [base/'mapped'/(style+'_'+kind)/head for kind in kinds for style in ('still','animated')]
        paths.append(base/'mapped'/head)
    for stem in paths:
        for suffix in ('.png','.webp'):
            path = stem.with_suffix(suffix)
            try:
                if path.is_file() and 0 < path.stat().st_size <= limit:
                    return str(path)
            except OSError:
                continue


class Preview(bytes):
    """Carry the exact eventual render key through the initial Discord upload."""
    def __new__(cls, data, key):
        result = super().__new__(cls, data)
        result.render_key = key
        return result


async def resolve(head, body, size=128, limit=LIMIT, *, head_data=None):
    head,body = normalize(head,body)
    limit = min(limit,LIMIT)
    override = local(head,body,True,limit)
    if override:
        return override
    if runtime:
        try:
            actor = variant(runtime.pack,head,body)
            if actor:
                key,spec = runtime.default(actor,size,head_data)
                preview = runtime.previews.get(actor)
                personalized = ('transform' in spec or spec['border']!='100014'
                                or spec['background']!='default')
                # This exact rendition already ships in Git. Avoid a worker and disk copy.
                if (preview and len(preview)<=limit and size==128 and spec['mode']=='still'
                        and not personalized):
                    runtime.count['bundled'] += 1
                    return preview
                data = await runtime.request(key,spec,1 if size==128 else 0)
                if data and len(data)<=limit:
                    return data
                first = runtime.first.get(key)
                if personalized and first is not None:
                    # Wait only for the first frame, never the complete animation.
                    try:
                        initial = await asyncio.wait_for(asyncio.shield(first), .85 if size==128 else 1.5)
                        if initial and len(initial)<=limit:
                            return Preview(initial,key)
                    except asyncio.TimeoutError:
                        pass
                if preview and len(preview)<=limit:
                    runtime.count['preview'] += 1
                    return Preview(preview,key)
        except Exception:
            log.exception('Avatar unavailable, using local mapping')
    return local(head,body,limit=limit)


def available(head,body):
    head,body = normalize(head,body)
    return bool(local(head,body,True) or local(head,body) or
                runtime and variant(runtime.pack,head,body) in runtime.previews)


async def start(environment):
    global runtime
    try:
        service = Service(ROOT/'data/avatar_cache'/environment)
        await service.open()
        runtime = service
    except Exception:
        log.exception('Avatar cache unavailable, preserving manual mappings')


async def close():
    global runtime
    if runtime:
        await runtime.close()
        runtime = None


class Service:
    def __init__(self, root, folder=None):
        self.cache = Cache(root)
        self.folder = folder
        self.queue = asyncio.PriorityQueue(32)
        self.serial = itertools.count()
        self.pending = {}
        self.first = {}
        self.failed = {}
        self.count = Counter()
        self.tasks = []
        self.warming = None
        self.loading = {}
        self.lock = asyncio.Lock()
        self.border = os.getenv('WWM_AVATAR_BORDER','100014')
        self.background = os.getenv('WWM_AVATAR_BACKGROUND','default')

    def load(self):
        self.revision,self.pack = catalog()
        self.folder = self.folder or installed(self.revision)
        self.previews = {}
        for actor,sha in self.pack['previews'].items():
            data = read_checked(CATALOG/'previews'/(actor+'.webp'),sha)
            if data:
                self.previews[actor] = data
        try:
            self.cache.load()
        except OSError:
            self.cache.error = True
        for key,row in list(self.cache.rows.items()):
            try:
                if recipe(self.pack,**row['spec'])[0]==key:
                    continue
            except (ValueError,TypeError,KeyError):
                pass
            del self.cache.rows[key]
            self.cache.path(key).unlink(missing_ok=True)
            self.cache.dirty=True

    async def open(self):
        if psutil is None:
            log.warning("Avatar prewarming paused because psutil is unavailable. On-demand rendering remains enabled.")
        await asyncio.to_thread(self.load)
        self.tasks = [asyncio.create_task(self.worker()) for _ in range(2 if os.name=='nt' else 1)]
        self.tasks.append(asyncio.create_task(self.maintain()))

    def default(self,actor,size,head_data=None):
        bg,border,transform = equipped(self.pack,actor,head_data,self.background,self.border)
        return recipe(self.pack,actor,bg,border,size,transform=transform)

    async def close(self):
        self.tasks.extend(self.loading.values())
        if self.warming:
            self.tasks.append(self.warming)
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks,return_exceptions=True)
        for event in self.pending.values():
            event.set()
        await self.flush()

    async def flush(self,unused=False):
        async with self.lock:
            remove = self.cache.prune(unused)
            if not self.cache.dirty:
                return
            snapshot = json.dumps(self.cache.rows,separators=(',',':')).encode()
            self.cache.dirty=False
            try:
                await asyncio.to_thread(self.cache.flush,remove,snapshot)
            except OSError:
                self.cache.error=self.cache.dirty=True

    def popular(self):
        now=time.time()
        return sorted(self.cache.rows.items(),key=lambda x:(bool(x[1].get('pin')),score(x[1],now)),reverse=True)[:30]

    def schedule_warm(self):
        if not self.warming or self.warming.done():
            self.warming = asyncio.create_task(self.warm())

    async def warm(self):
        if psutil is None:
            return
        for key,row in self.popular():
            if self.pending or psutil.cpu_percent()>75:
                return
            if key not in self.cache.memory and (row.get('pin') or row['uses']>=2):
                if sum(map(len,self.cache.memory.values()))+row.get('bytes',0)>self.cache.ram:
                    return
                await self.request(key,row['spec'],2)
                if key in self.pending:
                    await self.pending[key].wait()

    async def maintain(self):
        while True:
            try:
                if not self.folder:
                    self.folder = await asyncio.to_thread(installed,self.revision)
                await self.flush()
                self.failed={k:v for k,v in self.failed.items() if v>time.monotonic()}
                self.schedule_warm()
            except Exception:
                log.exception('Avatar cache maintenance failed')
            await asyncio.sleep(30)

    async def get(self,key):
        if key in self.cache.memory:
            self.cache.memory.move_to_end(key)
            return self.cache.memory[key]
        row = self.cache.rows.get(key,{})
        if row.get('sha'):
            if key not in self.loading:
                task = asyncio.create_task(asyncio.to_thread(read_checked,self.cache.path(key),row['sha']))
                self.loading[key] = task
                task.add_done_callback(lambda _: self.loading.pop(key,None))
            data = await asyncio.shield(self.loading[key])
            if key in self.cache.memory:
                return self.cache.memory[key]
            if data:
                self.cache.remember(key,data)
                return data
            row.pop('sha',None)
            row.pop('bytes',None)
            self.cache.dirty=True

    async def request(self,key,spec,priority=0,force=False):
        self.cache.touch(key,spec,0 if priority==2 else 1)
        if not force:
            data = await self.get(key)
            if data:
                if priority!=2:
                    self.count['hits']+=1
                return data
        if not self.folder:
            return
        # Disk reads can overlap a worker finishing the same variant.
        if not force and key in self.cache.memory:
            return self.cache.memory[key]
        if key in self.pending:
            self.count['shared']+=1
            return
        if not force and self.failed.get(key,0)>time.monotonic():
            return
        if self.queue.full():
            self.count['dropped']+=1
            return
        self.failed.pop(key,None)
        self.pending[key]=asyncio.Event()
        self.first[key]=asyncio.get_running_loop().create_future()
        self.queue.put_nowait((priority,next(self.serial),key,spec))
        self.count['queued']+=1

    async def encode(self,spec):
        env = {k:v for k,v in os.environ.items() if k.upper() in
               {'PATH','SYSTEMROOT','WINDIR','TEMP','TMP','LANG','VIRTUAL_ENV'}}
        proc = await asyncio.create_subprocess_exec(
            sys.executable,'-B','-m','utility.avatars.worker',str(self.folder),json.dumps(spec),
            cwd=ROOT,env=env,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL)
        try:
            async def collect():
                length = int.from_bytes(await proc.stdout.readexactly(4),'big')
                if length>LIMIT:
                    raise ValueError('Oversize avatar preview')
                if length:
                    first = await proc.stdout.readexactly(length)
                    if first[8:12]!=b'WEBP':
                        raise ValueError('Invalid avatar preview')
                    key,_ = recipe(self.pack,**spec)
                    self.first[key].set_result(first)
                return await proc.communicate()
            data,_ = await asyncio.wait_for(collect(),60)
            if proc.returncode or not 0<len(data)<=LIMIT or data[8:12]!=b'WEBP':
                raise ValueError('Encoder returned no usable WebP')
            return data
        finally:
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                await proc.wait()

    async def worker(self):
        while True:
            _,_,key,spec = await self.queue.get()
            started=time.monotonic()
            try:
                data = await self.encode(spec)
                elapsed=time.monotonic()-started
                self.cache.remember(key,data)
                if not self.first[key].done():
                    self.first[key].set_result(data)
                self.count['rendered']+=1
                async with self.lock:
                    row=self.cache.touch(key,spec,0)
                    row['cost']=round(elapsed,3)
                    try:
                        await asyncio.to_thread(atomic,self.cache.path(key),data)
                        row.update(sha=digest(data),bytes=len(data))
                    except OSError:
                        self.cache.error=True
                if self.count['rendered']%8==0 or sum(row.get('bytes',0) for row in self.cache.rows.values())>self.cache.disk:
                    await self.flush()
            except Exception:
                self.failed[key]=time.monotonic()+300
                self.count['failures']+=1
                log.exception('WebP render failed for %s',spec['actor'])
            finally:
                first = self.first.pop(key)
                if not first.done():
                    first.set_result(None)
                self.pending.pop(key).set()
                self.queue.task_done()

    def status(self):
        return dict(ready=bool(self.folder),previews=len(self.previews),busy=len(self.pending),
                    counts=dict(self.count),storage_error=self.cache.error,
                    memory=sum(map(len,self.cache.memory.values())),
                    disk=sum(r.get('bytes',0) for r in self.cache.rows.values()),
                    popular=[dict(key=k,**r) for k,r in self.popular()])
