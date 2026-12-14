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

    def test_equipped_settings_and_cache_identity(self):
        from utility.avatars.pack import chat_head, equipped
        pack=catalog()[1]
        actor='14-male'
        snapshot=dict(head='14',single_frame=100021,back_color=1,
                      head_transform=dict(head=14,scale_x=2,scale_y=2,x=.25,y=-.45,rotation=5))
        msg=dict(head_id=1,body_type='1',head_data=snapshot)
        head,body,data=chat_head(msg)
        self.assertEqual((head,body),('14',1))
        self.assertEqual(chat_head(dict(head_id=14,body_type=1))[:2],('14',1))
        self.assertEqual(chat_head(dict(head_id=14,body_type=1,head_data='bad'))[:2],('14',1))
        bg,border,tf=equipped(pack,actor,data,'default','100014')
        self.assertEqual((bg,border),('black','100021'))
        self.assertEqual(tf['x'],.25)
        key,spec=recipe(pack,actor,bg,border,transform=tf)
        self.assertEqual(recipe(pack,**spec)[0],key)
        self.assertNotEqual(key,recipe(pack,actor,bg,border)[0])
        for field in tf:
            changed=dict(tf)
            changed[field]+=.01
            self.assertNotEqual(key,recipe(pack,actor,bg,border,transform=changed)[0])
        self.assertNotEqual(key,recipe(pack,actor,bg,'100014',transform=tf)[0])
        for invalid in [dict(head=1,scale_x=2),dict(scale_x=float('nan')),dict(x=4),dict(rotation='bad'),None]:
            snapshot['head_transform']=invalid
            self.assertIsNone(equipped(pack,actor,snapshot,'default','100014')[2])

    def test_frame_selection(self):
        from utility.avatars.pack import equipped
        pack=catalog()[1]
        actor='1-female'
        def selected(**kwargs):
            return equipped(pack,actor,kwargs,'default','100014')[1]
        self.assertEqual(selected(single_frame=0),'0')
        self.assertEqual(selected(),'100014')  # Bot fallback without appearance data.
        self.assertEqual(selected(head='1'),'0')
        for missing in (None, 100007, 100008, 100016, 123456):
            self.assertEqual(selected(single_frame=missing),'0')
        self.assertEqual(selected(single_frame='100021',frames=[100014],carousel_enabled=1),'100021')
        self.assertEqual(selected(single_frame=100014,frames=[100021],carousel_enabled=2),'100014')
        self.assertEqual(selected(single_frame=100016,frames=[100021],carousel_enabled=2),'0')
        self.assertEqual(selected(frames=[100021],carousel_enabled=2),'0')
        self.assertEqual(selected(single_frame=100021,frames=[],carousel_enabled=2),'100021')
        self.assertEqual(selected(single_frame=100021,frames=[0,100014],carousel_enabled=2),'100021')
        self.assertEqual(recipe(pack,actor,border='0')[1]['border'],'0')
        for variant, mode in (('1-female','still'), ('97-female','play'), ('1063-female','still')):
            with self.subTest(variant=variant):
                _, spec = recipe(pack,variant,border='0',mode='play')
                self.assertEqual((spec['border'],spec['mode']),('0',mode))
                with self.assertRaisesRegex(ValueError,'Unsupported combination'):
                    recipe(pack,variant,border='0',mode='vx_in')

    def test_cocos_offsets_and_clipping(self):
        from utility.avatars.renderer import portrait_transform
        image=Image.new('RGBA',(256,256),'white')
        for x in range(145,159):
            for y in range(166,181):
                image.putpixel((x,y),(255,0,0,255))
        adjust=portrait_transform(image.size,dict(scale_x=2,scale_y=2,x=.25,y=-.48,rotation=0))
        output=adjust(image)
        self.assertEqual(output.getbbox(),(36,36,220,220))
        self.assertEqual(output.getpixel((128,128)),(255,0,0,255))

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

    async def test_missing_cpu_monitor_skips_only_warming(self):
        with patch.object(service,'psutil',None):
            key,spec=self.app.default('14-male',128)
            self.app.cache.touch(key,spec)['pin']=True
            await self.app.warm()
            self.assertFalse(self.app.pending)
            self.assertEqual(await service.resolve(14,1),self.app.previews['14-male'])
            self.assertIn(key,self.app.pending)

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
