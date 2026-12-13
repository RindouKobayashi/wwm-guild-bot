"""Offline regression checks for the market report's bulk likes reader."""
import ast
import asyncio
from collections import Counter
import logging
from pathlib import Path
from typing import Dict, List, Set, Tuple
import unittest
import weakref

BOT = Path(__file__).resolve().parents[3]


def load_bulk(fetch):
    # Load the real queue and bulk entry point without importing settings,
    # starting Discord, reading credentials, or making any network requests.
    path = BOT / 'utility' / 'wwm.py'
    names = {'run_concurrent', 'get_bulk_topics_likes'}
    tree = ast.parse(path.read_text(encoding='utf-8-sig'))
    nodes = [n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name in names]
    assert {n.name for n in nodes} == names
    scope = dict(asyncio=asyncio, Dict=Dict, List=List, Tuple=Tuple,
                 logger=logging.getLogger(__name__), get_topics_likes=fetch)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), 'exec'), scope)
    return scope['get_bulk_topics_likes']


class BulkTopicLikesTests(unittest.IsolatedAsyncioTestCase):
    async def test_market_counts_for_supported_reply_shapes(self):
        fixtures = {
            'int': {'result': {129: {'n_likes': 6}, '129': {'n_likes': 99}}},
            'str': {'result': {'129': {'n_likes': 14}}},
            'zero': {'result': {129: {'n_likes': 0}}},
            'missing-count': {'result': {129: {}}},
            'int-first': {'result': {129: None, '129': {'n_likes': 99}}},
            'other-topic': {'result': {130: {'n_likes': 99}}},
            'empty': {'result': {}}, 'missing-result': {}, 'timeout': None,
            'bad-payload': {'result': [129]},
            'bad-count': {'result': {129: {'n_likes': {'invalid': 1}}}},
            'bad-response': [], 'error': ValueError('synthetic error'),
            'cancelled-request': asyncio.CancelledError(),
        }
        calls = []

        async def fetch(uuid, hostnum):
            calls.append((uuid, hostnum))
            value = fixtures[uuid]
            if isinstance(value, BaseException):
                raise value
            return value

        bulk = load_bulk(fetch)
        targets = [(pid, 60 + i) for i, pid in enumerate(fixtures)]
        self.assertEqual(await bulk([]), {})
        actual = await bulk(targets)
        expected = dict.fromkeys(fixtures, 0)
        expected.update({'int': 6, 'str': 14})
        self.assertEqual(actual, expected)
        self.assertEqual(list(actual), list(expected))
        self.assertEqual(Counter(calls), Counter(targets))

    async def test_same_request_count_and_in_flight_cap(self):
        running = peak = 0
        calls = []
        saturated = asyncio.Event()
        release = asyncio.Event()

        async def fetch(uuid, hostnum):
            nonlocal running, peak
            calls.append((uuid, hostnum))
            running += 1
            peak = max(peak, running)
            if running == 10:
                saturated.set()
            try:
                await release.wait()
                return {'result': {129: {'n_likes': hostnum}}}
            finally:
                running -= 1

        targets = [(f'p{i}', i) for i in range(400)]
        job = asyncio.create_task(load_bulk(fetch)(targets))
        try:
            await asyncio.wait_for(saturated.wait(), timeout=3)
            self.assertEqual(len(calls), 10)
        finally:
            release.set()
            actual = await asyncio.wait_for(job, timeout=5)
        self.assertEqual(actual, dict(targets))
        self.assertEqual(Counter(calls), Counter(targets))
        self.assertEqual(peak, 10)
        self.assertEqual(running, 0)

    async def test_completed_full_reply_freed_before_slowest_request_finishes(self):
        release = asyncio.Event()
        started = asyncio.Event()
        disposed = asyncio.Event()
        refs = []

        class FullReply(dict):
            pass

        async def fetch(uuid, hostnum):
            if uuid == 'slow':
                started.set()
                await release.wait()
                return {'result': {'129': {'n_likes': 2}}}
            raw = FullReply(result={129: {'n_likes': 1}}, unrelated=bytearray(65536))
            refs.append(weakref.ref(raw, lambda _: disposed.set()))
            return raw

        job = asyncio.create_task(load_bulk(fetch)([('fast', 1), ('slow', 2)], max_concurrency=2))
        try:
            await asyncio.wait_for(started.wait(), timeout=3)
            await asyncio.wait_for(disposed.wait(), timeout=3)
            self.assertIsNone(refs[0]())
            self.assertFalse(job.done())
        finally:
            release.set()
            result = await asyncio.wait_for(job, timeout=3)
        self.assertEqual(result, {'fast': 1, 'slow': 2})

    async def test_market_sort_uses_the_returned_counts(self):
        path = BOT / 'cogs' / 'market_cog.py'
        tree = ast.parse(path.read_text(encoding='utf-8-sig'))
        sort_node, = [n for n in tree.body if isinstance(n, ast.FunctionDef)
                      and n.name == '_sort_key']
        scope = dict(Dict=Dict, Set=Set)
        exec(compile(ast.Module(body=[sort_node], type_ignores=[]), str(path), 'exec'), scope)

        async def fetch(uuid, hostnum):
            return {'result': {129: {'n_likes': hostnum}}, 'irrelevant': [1, 2, 3]}

        counts = await load_bulk(fetch)([('low', 1), ('high', 18)])
        players = [(pid, pid, 'id', 100, 110, 10, True, 1, 'guild', 17, 1)
                   for pid in ('low', 'no-data', 'high')]
        sorted_players = sorted(players, key=lambda p: scope['_sort_key'](p, counts, set()))
        self.assertEqual([p[0] for p in sorted_players], ['high', 'low', 'no-data'])

    async def test_duplicate_player_uses_last_value_not_fastest_value(self):
        release_first = asyncio.Event()

        async def fetch(uuid, hostnum):
            if hostnum == 1:
                await release_first.wait()
            else:
                release_first.set()
            return {'result': {129: {'n_likes': hostnum}}}

        bulk = load_bulk(fetch)
        self.assertEqual(await bulk([('duplicate', 1), ('duplicate', 2)], max_concurrency=2),
                         {'duplicate': 2})


if __name__ == '__main__':
    unittest.main()
