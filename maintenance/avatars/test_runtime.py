"""All tests run locally. No game access, Discord requests or live users."""
import asyncio
import io
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from PIL import Image
from utility.avatars import service
from utility.avatars.cache import Cache, DAY, score
from utility.avatars.pack import CATALOG, catalog, digest, normalize, recipe, variant


class Catalogue(unittest.TestCase):
    def test_all_previews(self):
        pack=catalog()[1]
        self.assertEqual(len(pack['avatars']),528)
        for name,sha in pack['previews'].items():
            data=(CATALOG/'previews'/(name+'.webp')).read_bytes()
            self.assertEqual(digest(data),sha)
            with Image.open(io.BytesIO(data)) as im:
                self.assertEqual(im.size,(128,128))
                self.assertEqual(im.n_frames,1)
                im.load()
                self.assertTrue(im.getbbox())
            recipe(pack,name)

    def test_choices(self):
        self.assertEqual(normalize('0014','1'),('14',1))
        for bad in ('..','/','１',False,'0',-1,'2.4','8'*10000):
            self.assertEqual(normalize(bad,None),(None,None))
        p={'avatars':{'1-male':{},'1-female':{'id':1}}}
        self.assertIsNone(variant(p,'1',None))
        p['avatars']['1-male']={'id':1}
        self.assertEqual(variant(p,'1',None),'1-female')
        pack=catalog()[1]
        k=recipe(pack,'14-male')[0]
        self.assertNotEqual(k,recipe(pack,'14-male',size=256)[0])
        self.assertNotEqual(k,recipe(pack,'14-male',border='100021')[0])
        with self.assertRaises(ValueError):
            recipe(pack,'14-male',mode='../')
        pack['layers'][pack['avatars']['14-male']['borders']['100014']]['sha256']='0'*64
        self.assertNotEqual(k,recipe(pack,'14-male')[0])

    def test_eviction(self):
        c=Cache('.',disk=12,ram=8)
        c.remember('a',b'12345')
        c.remember('b',b'12345')
        self.assertEqual(list(c.memory),['b'])
        for k in 'abc':
            c.touch(k,{}).update(bytes=6)
        c.rows['a']['pin']=True
        c.rows['b']['cost']=5
        self.assertGreater(score(c.rows['b'],time.time()),score(c.rows['c'],time.time()))
        c.prune()
        self.assertEqual(set(c.rows),{'a','b'})
        for row in c.rows.values():
            row['last']-=31*DAY
        c.prune()
        self.assertEqual(set(c.rows),{'a'})


class Runtime(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.app=service.Service(self.root/'cache',self.root)
        self.app.load()
        self.app.encode=AsyncMock(return_value=self.app.previews['1-male'])
        override=patch.multiple(service,ROOT=self.root,runtime=self.app)
        override.start()
        self.addCleanup(override.stop)
        self.addAsyncCleanup(self.app.close)

    async def test_static_chat_uses_bundled_bytes(self):
        with patch.dict('os.environ',WWM_AVATAR_BORDER='100014'):
            self.app.background='default'
            self.app.border='100014'
            self.assertEqual(await service.resolve(1,0),self.app.previews['1-female'])
            self.assertFalse(self.app.pending)

    async def test_fallback(self):
        self.app.folder=None
        self.assertIsNone(await service.resolve('../',0))
        manual=self.root/'data/avatars/mapped/still_shared/14.png'
        manual.parent.mkdir(parents=True)
        manual.write_bytes(b'fixture')
        self.assertEqual(await service.resolve(14,1),self.app.previews['14-male'])
        override=self.root/'data/avatars/overrides/14-male.webp'
        override.parent.mkdir()
        override.write_bytes(b'fixture')
        self.assertEqual(await service.resolve(14,1),str(override))
        override.unlink()
        del self.app.previews['14-male']
        self.assertEqual(await service.resolve(14,1),str(manual))
        self.assertIsNone(await service.resolve(14,1,limit=2))
        self.assertIsNone(await service.resolve(999999,1))

    async def test_share_and_corrupt_disk(self):
        await asyncio.gather(*(service.resolve(14,1) for i in range(10)))
        self.assertEqual(len(self.app.pending),1)
        self.app.tasks.append(asyncio.create_task(self.app.worker()))
        await self.app.queue.join()
        self.app.encode.assert_awaited_once()
        key,spec=self.app.default('14-male',128)
        self.app.cache.memory.clear()
        self.app.cache.path(key).write_bytes(b'invalid')
        self.assertEqual(await service.resolve(14,1),self.app.previews['14-male'])
        await self.app.queue.join()
        self.assertEqual(self.app.encode.await_count,2)

    async def test_backpressure(self):
        for actor in list(self.app.pack['avatars'])[:35]:
            await self.app.request(*self.app.default(actor,256))
        self.assertEqual(len(self.app.pending),32)
        self.assertEqual(self.app.count['dropped'],3)

    async def test_failure_cooldown(self):
        self.app.encode.side_effect=ValueError('fixture')
        self.app.tasks.append(asyncio.create_task(self.app.worker()))
        with self.assertLogs(service.log,level='ERROR'):
            await service.resolve(14,1)
            await self.app.queue.join()
        self.assertEqual(await service.resolve(14,1),self.app.previews['14-male'])
        self.app.encode.assert_awaited_once()

    async def test_controls(self):
        from utility.avatars.bridge import handle
        import json
        self.app.tasks.append(asyncio.create_task(self.app.worker()))
        result=json.loads((await handle(dict(action='build',spec=dict(actor='14-male')))).body)
        self.assertTrue(result['pending'])
        await self.app.queue.join()
        key=result['key']
        await handle(dict(action='pin',key=key))
        self.assertTrue(self.app.cache.rows[key]['pin'])
        self.assertEqual((await handle(dict(action='image',key=key))).body,self.app.previews['1-male'])
        await handle(dict(action='unpin',key=key))
        self.assertFalse(self.app.cache.rows[key]['pin'])
