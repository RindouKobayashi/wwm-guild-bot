"""Run inside a clean checkout or an isolated representative layer slice."""
import asyncio
import io
import sys
import tempfile
import time
from pathlib import Path

from PIL import Image, __version__

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from utility.avatars import service
from utility.avatars.pack import recipe


async def main(root):
    app=service.Service(root)
    await app.open()
    service.runtime=app
    assert len(app.previews)==528 and app.folder
    print(sys.platform,sys.version.split()[0],__version__,len(app.previews),'verified previews')
    start=time.perf_counter()
    first=await asyncio.gather(*(service.resolve(14,1) for _ in range(12)))
    assert len(set(first))==1 and app.count['queued']==1 and app.count['shared']==11
    print('12 cold responses ms',round(1000*(time.perf_counter()-start),1))
    ticks=0
    while app.pending:
        await asyncio.sleep(.05)
        ticks+=1
    assert ticks and not app.failed
    start=time.perf_counter()
    hot=await service.resolve('14','1')
    print('render s',app.popular()[0][1]['cost'],'event loop ticks',ticks,'RAM ms',round(1000*(time.perf_counter()-start),2))
    assert hot!=first[0] and Image.open(io.BytesIO(hot)).n_frames>1
    assert await service.resolve(14,1,limit=len(first[0]))==first[0]
    for actor,bg,border,size,mode in [
            ('1-female','black','100021',128,'still'),
            ('1-female','default','100014',128,'vx_in'),
            ('1051-female','default','100014',128,'play'),
            ('90-female','default','100014',256,'play')]:
        key,spec=recipe(app.pack,actor,bg,border,size,mode)
        await app.request(key,spec)
        await app.queue.join()
        data=await app.get(key)
        assert data and not app.failed,actor
        im=Image.open(io.BytesIO(data))
        print(actor,mode,im.size,im.n_frames,len(data),'bytes',app.cache.rows[key]['cost'],'s')
        assert (im.n_frames>1)==(actor=='90-female' or mode=='vx_in')
    await service.close()
    app=service.Service(root)
    await app.open()
    service.runtime=app
    start=time.perf_counter()
    assert await service.resolve(14,1)==hot and not app.count['queued']
    print('restarted cache ms',round(1000*(time.perf_counter()-start),2))
    await service.close()


if __name__=='__main__':
    with tempfile.TemporaryDirectory() as tmp:
        asyncio.run(main(Path(tmp)))
