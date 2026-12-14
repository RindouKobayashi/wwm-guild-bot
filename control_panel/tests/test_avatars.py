import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock,patch

from aiohttp import ClientSession, web
from aiohttp.test_utils import TestClient, TestServer
from control_panel.avatars import Assets,download,peer_url
from control_panel.server import Panel, create_app
from utility.avatars.pack import digest


class Transfers(unittest.IsolatedAsyncioTestCase):
    def test_peer(self):
        panel=SimpleNamespace(hostname='pi.tail.ts.net',other_url='https://main.tail.ts.net:8443/')
        self.assertEqual(peer_url(panel),'https://main.tail.ts.net:8443/api/avatars')
        for url in ('http://main.tail.ts.net:8443','https://pi.tail.ts.net:8443','https://evil.ts.net:8443',
                    'https://main.tail.ts.net:8443/x','https://owner@main.tail.ts.net:8443'):
            panel.other_url=url
            with self.assertRaises(ValueError):
                peer_url(panel)

    async def test_activation_requires_complete_verified_set(self):
        panel=SimpleNamespace(hostname='pi.tail.ts.net',other_url='https://main.tail.ts.net:8443')
        assets=Assets(panel)
        blob=b'fixture'
        sha=digest(blob)
        row=dict(file='layers/'+sha+'.png',sha256=sha,size=len(blob))
        assets.rows={sha:row}
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp, patch('control_panel.avatars.STORE',Path(tmp)):
            previous=Path(tmp)/'old'/row['file']
            previous.parent.mkdir(parents=True)
            previous.write_bytes(blob)
            dest=Path(tmp)/assets.rev
            with patch('control_panel.avatars.ClientSession',side_effect=OSError):
                previous.write_bytes(b'damaged')
                await assets.run('sync')
                self.assertFalse((dest/'manifest.json').exists())
                previous.write_bytes(blob)
                await assets.run('sync')
                self.assertEqual(assets.state['message'],'Verified')
                self.assertEqual(digest((dest/'manifest.json').read_bytes()),assets.rev)
                self.assertEqual((dest/row['file']).read_bytes(),blob)

    async def test_resume_and_hash(self):
        async def serve(request):
            if request.headers.get('Range')=='bytes=3-':
                return web.Response(body=b'def',status=206,headers={'Content-Range':'bytes 3-5/6'})
            return web.Response(body=b'broken')
        app=web.Application()
        app.router.add_get('/',serve)
        async with TestServer(app) as server, ClientSession() as http:
            with tempfile.TemporaryDirectory() as tmp:
                path=Path(tmp)/'layer.png'
                path.with_suffix('.part').write_bytes(b'abc')
                row=dict(sha256=digest(b'abcdef'),size=6)
                await download(http,server.make_url('/'),path,row)
                self.assertEqual(path.read_bytes(),b'abcdef')
                with self.assertRaises(ValueError):
                    await download(http,server.make_url('/'),path,row)
                self.assertEqual(path.read_bytes(),b'abcdef')


class PrivatePanel(unittest.IsolatedAsyncioTestCase):
    async def test_owner_csrf_and_preview(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake=SimpleNamespace(client='123',origin='http://127.0.0.1:8767',logs=Path(tmp)/'logs',
                                 children={},env={},close=AsyncMock(),states=AsyncMock(return_value={}),last={})
            with patch('control_panel.server.Supervisor',return_value=fake),patch('control_panel.server.BOT',Path(tmp)):
                panel=Panel('test','owner@example.test','pc.tail.example.ts.net')
            panel.sample=AsyncMock()
            panel.operational=AsyncMock()
            panel.tailscale_checks=AsyncMock()
            headers={'Host':panel.hostname+':8443','Tailscale-User-Login':panel.owner}
            async with TestClient(TestServer(create_app(panel))) as client:
                url='/api/avatars/'
                self.assertEqual((await client.get(url+'catalog')).status,403)
                self.assertEqual((await client.get(url+'layers/invalid',headers=headers)).status,404)
                self.assertEqual((await client.post(url+'manage',headers=headers,json={'action':'verify'})).status,403)
                self.assertEqual((await client.get(url+'preview/1-female',headers=headers)).content_type,'image/webp')
                payload=await (await client.get(url+'catalog',headers=headers)).json()
                self.assertEqual(len(payload['actors']),528)
                self.assertIsNone((await (await client.get(url+'status',headers=headers)).json())['bot'])
