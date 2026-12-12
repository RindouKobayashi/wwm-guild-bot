"""Aggregate diagnostics only. One optional, time-limited allocation comparison."""
import asyncio
import gc
import time
import tracemalloc
from pathlib import Path


def counts(bot, lag, queued):
    from .commands import active_count
    from .jobs import states
    views = getattr(getattr(bot, '_connection', None), '_view_store', None)
    return dict(tasks=len(asyncio.all_tasks()), members=sum(len(g.members) for g in bot.guilds),
                messages=len(bot.cached_messages), views=len(bot.persistent_views), guilds=len(bot.guilds),
                cogs=len(bot.cogs), queue=queued, lag_ms=round(max(0, lag)*1000, 1),
                commands=active_count(), jobs=sum(j.get('phase')=='running' for j in states.values()),
                names=sum(len(getattr(c,'_name_cache',{})) for c in bot.cogs.values()),
                tracked_views=len(getattr(views, '_views', {})),
                interactions=len(getattr(views, '_synced_message_views', {})),
                gc_collections=sum(s['collections'] for s in gc.get_stats()))


class Profile:
    def __init__(self):
        self.last = 0
        self.result = None
        self.task = None

    async def run(self, duration=60):
        if tracemalloc.is_tracing():
            self.result = {'state':'Another profiler is active'}
            return
        self.result = {'state':'Sampling for 60 seconds'}
        tracemalloc.start(1)
        try:
            first = await asyncio.to_thread(tracemalloc.take_snapshot)
            await asyncio.sleep(duration)
            def compare():
                diff = tracemalloc.take_snapshot().compare_to(first, 'lineno')
                return [dict(file=Path(d.traceback[0].filename).name, line=d.traceback[0].lineno,
                             kib=round(d.size_diff/1024, 1)) for d in diff if d.size_diff>0][:10]
            self.result = dict(state='Finished', at=time.time(), sites=await asyncio.to_thread(compare))
        except Exception:
            self.result = {'state':'Profile failed'}
        finally:
            tracemalloc.stop()

    def poll(self, requested):
        if requested > self.last and 0 <= time.time()-requested < 30 and (not self.task or self.task.done()):
            self.last = requested
            self.task = asyncio.create_task(self.run())
        return self.result
