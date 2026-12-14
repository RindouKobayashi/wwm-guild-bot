"""Build the Discord layer pack on the workstation from a reviewed Studio release."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from hashlib import file_digest, sha256
from io import BytesIO
import json
from pathlib import Path
import struct
import sys
import zlib

from PIL import Image, __version__

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from utility.avatars.renderer import read_layer, read_manifest, render_webp

SIZE = (256,256)


def chunk(tag, payload):
    return struct.pack('>I', len(payload))+tag+payload+struct.pack('>I',zlib.crc32(tag+payload))


def encode_layer(job):
    source,canvas,key,entry,output = job
    count = entry['frames']
    name = output/(key+'.png')
    hashes = []
    with read_layer(source,entry,canvas) as frame, name.open('wb') as dst:
        dst.write(b'\x89PNG\r\n\x1a\n')
        dst.write(chunk(b'IHDR',struct.pack('>II5B',*SIZE,8,6,0,0,0)))
        if count>1:
            dst.write(chunk(b'acTL',struct.pack('>II',count,1)))
        seq = 0
        for i in range(count):
            # These bytes already use premultiplied alpha, including additive RGB.
            image = Image.merge('RGBa',frame(i).split()).resize(SIZE,Image.Resampling.LANCZOS)
            pixels = image.tobytes()
            hashes.append(sha256(pixels).digest())
            if count>1:
                dst.write(chunk(b'fcTL',struct.pack('>5I2H2B',seq,*SIZE,0,0,1,30,0,0)))
                seq += 1
            # Full source-replacement frames retain zero-alpha RGB and repeated samples.
            stride = SIZE[0]*4
            data = zlib.compress(b''.join(b'\0'+pixels[y:y+stride] for y in range(0,len(pixels),stride)),1)
            if i:
                dst.write(chunk(b'fdAT',struct.pack('>I',seq)+data))
                seq += 1
            else:
                dst.write(chunk(b'IDAT',data))
    with name.open('ab') as dst:
        dst.write(chunk(b'IEND',b''))
    with name.open('rb') as handle:
        digest = file_digest(handle,'sha256').hexdigest()
    record = dict(file=name.name,frames=count,sha256=digest,size=name.stat().st_size)
    with read_layer(output,record,SIZE) as saved:
        for i,expected in enumerate(hashes):
            if sha256(saved(i).tobytes()).digest()!=expected:
                raise ValueError(f'Changed layer pixels {key} at {i}')
    final = output/(digest+'.png')
    name.replace(final)
    record['file'] = 'layers/'+final.name
    return key,record


def preview(job):
    output,key = job
    data = render_webp(output,key,'default','100014',animated=False,max_side=128)
    (output/'previews'/(key+'.webp')).write_bytes(data)
    return key,sha256(data).hexdigest()


def export(studio,output,workers):
    source,pack,canvas = read_manifest(studio/'bundle')
    original = sha256((source/'manifest.json').read_bytes()).hexdigest()
    if original!=json.loads((studio/'release.json').read_bytes())['pack_sha256']:
        raise ValueError('Studio manifest changed')
    output.mkdir(parents=True,exist_ok=False)
    layers = output/'layers'
    layers.mkdir()
    (output/'previews').mkdir()
    pack.update(canvas=list(SIZE),studio_sha256=original,export_pillow=__version__)
    jobs = [(source,canvas,k,v,layers) for k,v in pack['layers'].items()]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for i,(key,record) in enumerate(pool.map(encode_layer,jobs),1):
            pack['layers'][key] = record
            if i%50==0:
                print('Verified layers',i,len(jobs),flush=True)
        manifest = output/'manifest.json'
        manifest.write_text(json.dumps(pack,separators=(',',':')),encoding='utf8')
        pack['previews'] = dict(pool.map(preview,[(output,k) for k in pack['avatars']]))
        raw = json.dumps(pack,separators=(',',':')).encode()
        manifest.write_bytes(raw)
        read_manifest(output)
        (output/'release.sha256').write_text(sha256(raw).hexdigest(),encoding='ascii')
        print(len(pack['previews']),'variants',sum(p.stat().st_size for p in layers.iterdir()),'bytes')


if __name__=='__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('studio',type=Path)
    cli.add_argument('output',type=Path)
    cli.add_argument('--workers',type=int,choices=range(1,7),default=3)
    args = cli.parse_args()
    export(args.studio.resolve(),args.output.resolve(),args.workers)
