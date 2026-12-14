"""Owner-only catalogue, managed bot bridge and resumable private layer delivery."""
import asyncio
import os
import shutil
from urllib.parse import urlsplit

from aiohttp import ClientSession, ClientTimeout, web

from utility.avatars.cache import atomic, read_checked
from utility.avatars.pack import CATALOG, STORE, catalog, installed, valid
from utility.avatars.renderer import manifest_options


def peer_url(panel):
    peer = urlsplit(panel.other_url)
    suffix = panel.hostname.partition('.')[2]
    if (peer.scheme!='https' or peer.port!=8443 or not suffix.endswith('.ts.net')
            or not (peer.hostname or '').endswith('.'+suffix) or peer.hostname==panel.hostname
            or peer.username is not None or peer.password is not None or peer.path not in ('','/')
            or peer.query or peer.fragment):
        raise ValueError('Configure the other private panel first')
    return f'https://{peer.hostname}:8443/api/avatars'


async def download(http,url,path,row):
    part=path.with_suffix('.part')
    offset=part.stat().st_size if part.exists() else 0
    size=row['size']
    if offset>=size:
        offset=0
    headers={'Range':f'bytes={offset}-'} if offset else {}
    async with http.get(url,headers=headers,allow_redirects=False) as response:
        if response.status==200:
            offset=0
        elif (response.status!=206 or not offset or
              response.headers.get('Content-Range')!=f'bytes {offset}-{size-1}/{size}'):
            raise ValueError('Main panel unavailable or missing matching layers')
        with part.open('ab' if offset else 'wb') as stream:
            async for chunk in response.content.iter_chunked(256*1024):
                offset+=len(chunk)
                if offset>size:
                    raise ValueError('Layer exceeded reviewed size')
                await asyncio.to_thread(stream.write,chunk)
    if not await asyncio.to_thread(valid,part,row):
        part.unlink(missing_ok=True)
        raise ValueError('Layer verification failed')
    part.replace(path)


class Assets:
    def __init__(self,panel):
        self.panel=panel
        self.task=None
        self.state=dict(message='Waiting for catalogue')
        self.rows={}
        try:
            self.rev,self.pack=catalog()
            self.rows={r['sha256']:r for r in self.pack['layers'].values()}
            self.options=[manifest_options(self.pack,k) for k in sorted(self.pack['avatars'],key=lambda k:int(k.split('-')[0]))]
            self.state=dict(message='Installed' if installed(self.rev) else 'Previews only')
        except (OSError,ValueError,KeyError):
            self.rows={}
            self.state=dict(message='Check committed catalogue and checksum')

    async def startup(self,app):
        if (self.rows and self.panel.environment=='production' and self.panel.other_url
                and getattr(self.panel,'start_stack',False) and not installed(self.rev)):
            self.launch('sync')

    def launch(self,action):
        if self.task and not self.task.done():
            raise web.HTTPConflict(text='Avatar maintenance already running')
        self.task=asyncio.create_task(self.run(action))
        self.panel.tasks.append(self.task)
        self.task.add_done_callback(self.panel.tasks.remove)

    async def run(self,action):
        self.state=dict(message='Checking layers',done=0,total=len(self.rows),running=True)
        try:
            src=installed(self.rev)
            sync=action=='sync'
            if sync:
                url=peer_url(self.panel)
                dest=STORE/self.rev
                (dest/'layers').mkdir(parents=True,exist_ok=True)
            elif not src:
                raise ValueError('No matching layer pack installed')
            else:
                dest=src
            missing=[]
            previous=list(STORE.glob('*/layers')) if sync else []
            for sha,row in self.rows.items():
                path=dest/row['file']
                if not await asyncio.to_thread(valid,path,row):
                    if not sync:
                        raise ValueError('Damaged layer '+sha[:12])
                    for directory in previous:
                        other=directory/path.name
                        if other!=path and await asyncio.to_thread(valid,other,row):
                            try:
                                path.unlink(missing_ok=True)
                                os.link(other,path)
                                break
                            except OSError:
                                # Some Windows folders and filesystems disallow hard links.
                                if shutil.disk_usage(dest).free < row['size'] + 512*1024**2:
                                    raise ValueError('Free more space to reuse existing layers')
                                part=path.with_suffix('.part')
                                await asyncio.to_thread(shutil.copyfile,other,part)
                                if not await asyncio.to_thread(valid,part,row):
                                    part.unlink(missing_ok=True)
                                    continue
                                part.replace(path)
                                break
                    else:
                        missing.append((path,row))
                        continue
                self.state['done']+=1
            if missing:
                if shutil.disk_usage(dest).free<sum(r['size'] for _,r in missing)+512*1024**2:
                    raise ValueError('Free more space for the remaining layers and 512 MiB reserve')
                self.state['message']='Downloading and verifying'
                async with ClientSession(trust_env=False,auto_decompress=False,timeout=ClientTimeout(total=600,sock_connect=10,sock_read=45)) as http:
                    async with http.get(url+'/version',allow_redirects=False) as response:
                        if response.status!=200 or await response.text()!=self.rev:
                            raise ValueError('Start the main panel with the same reviewed pack and check owner access')
                    for path,row in missing:
                        await download(http,url+'/layers/'+row['sha256'],path,row)
                        self.state['done']+=1
            if sync:
                from utility.avatars.pack import digest
                raw=(CATALOG/'manifest.json').read_bytes()
                if digest(raw)!=self.rev:
                    raise ValueError('Catalogue changed during transfer. Restart the panel')
                atomic(dest/'manifest.json',raw)
            self.state['message']='Verified'
        except ValueError as exc:
            self.state['message']=str(exc)
        except Exception:
            self.state['message']='Transfer interrupted. Check free space and main panel, then resume.'
        finally:
            self.state['running']=False

    async def route(self,request):
        if not self.rows:
            raise web.HTTPServiceUnavailable(text=self.state['message'])
        part=request.match_info['part']
        key=request.match_info.get('key')
        if part=='catalog':
            return web.json_response(dict(actors=self.options,revision=self.rev,total=sum(r['size'] for r in self.rows.values())))
        if part=='preview':
            sha=self.pack['previews'].get(key)
            if sha:
                data=await asyncio.to_thread(read_checked,CATALOG/'previews'/(key+'.webp'),sha)
                if data:
                    return web.Response(body=data,content_type='image/webp')
        if part in ('layers','version'):
            root=installed(self.rev)
            if root and part=='version':
                return web.Response(text=self.rev)
            if root and key in self.rows:
                path=root/self.rows[key]['file']
                if path.resolve().parent==root.resolve()/'layers' and path.is_file():
                    return web.FileResponse(path)
        if part=='status':
            info=dict(transfer=self.state,installed=bool(installed(self.rev)),peer=bool(self.panel.other_url))
            try:
                info['bot']=await self.bridge(dict(action='status'))
            except Exception:
                info['bot']=None
            return web.json_response(info)
        if part=='image' and key:
            return await self.bridge(dict(action='image',key=key))
        raise web.HTTPNotFound()

    async def bridge(self,body):
        port=self.panel.workspace.bridge_port()
        async with ClientSession(trust_env=False,timeout=ClientTimeout(total=5)) as client:
            async with client.post(f'http://127.0.0.1:{port}/avatars',json=body,
                                   headers={'Authorization':'Bearer '+self.panel.secret},allow_redirects=False) as response:
                if response.status==200:
                    if response.content_type=='image/webp':
                        return web.Response(body=await response.read(),content_type='image/webp')
                    return await response.json()
                raise web.HTTPConflict(text='Avatar unavailable. Check the managed bot, selection and cache.')

    async def command(self,request):
        body=await request.json()
        if not self.rows or not isinstance(body,dict):
            raise web.HTTPBadRequest()
        action=body.get('action')
        if action in ('sync','verify'):
            if action=='sync' and self.panel.environment!='production':
                raise web.HTTPBadRequest(text='Import layers from the main computer on the Pi')
            self.launch(action)
            return web.json_response(dict(started=True),status=202)
        if action not in ('build','regenerate','pin','unpin','warm','clean','check'):
            raise web.HTTPBadRequest()
        result=await self.bridge(body)
        return web.json_response(result,status=202 if result.get('pending') else 200)


def install(app,panel):
    assets=Assets(panel)
    app.on_startup.append(assets.startup)
    app.router.add_get('/api/avatars/{part}',assets.route)
    app.router.add_get('/api/avatars/{part}/{key}',assets.route)
    app.router.add_post('/api/avatars/manage',assets.command)
