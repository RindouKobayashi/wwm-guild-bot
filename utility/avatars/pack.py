"""Only the reviewed manifest and preview set belong in Git."""
import hashlib
import json
import re
from pathlib import Path

from .renderer import manifest_options, read_manifest

ROOT = Path(__file__).resolve().parents[2]
CATALOG = ROOT/'assets/avatars'
BUILD = ROOT/'data/avatar-build'
STORE = ROOT/'data/avatar_assets'
LIMIT = 8 * 1024**2


def digest(data):
    return hashlib.sha256(data).hexdigest()


def valid(path, record):
    try:
        if path.stat().st_size != record['size']:
            return False
        with path.open('rb') as stream:
            h = hashlib.sha256()
            for chunk in iter(lambda: stream.read(1024*1024),b''):
                h.update(chunk)
            return h.hexdigest() == record['sha256']
    except OSError:
        return False


def catalog(folder=CATALOG):
    _, pack, _ = read_manifest(folder)
    revision = digest((folder/'manifest.json').read_bytes())
    if revision != (folder/'release.sha256').read_text('ascii').strip():
        raise ValueError('Avatar catalogue checksum mismatch')
    if set(pack['previews']) != set(pack['avatars']):
        raise ValueError('Incomplete preview set')
    for key in pack['avatars']:
        if not re.fullmatch(r'[0-9]{1,12}-(male|female)',key):
            raise ValueError('Invalid variant')
    for row in pack['layers'].values():
        sha = row['sha256']
        if not re.fullmatch('[0-9a-f]{64}',sha) or row['file'] != 'layers/'+sha+'.png':
            raise ValueError('Invalid layer')
    return revision, pack


def installed(revision):
    for folder in (BUILD, STORE/revision):
        try:
            if digest((folder/'manifest.json').read_bytes()) == revision and (folder/'layers').is_dir():
                return folder
        except OSError:
            pass
    return None


def normalize(head, body):
    value = str(head).strip()
    if not re.fullmatch('[0-9]{1,12}',value) or not int(value):
        return None, None
    return str(int(value)), {'0':0,'1':1}.get(str(body))


def variant(pack, head, body):
    if head is None:
        return None
    female, male = head+'-female', head+'-male'
    if body is None:
        if pack['avatars'].get(female) != pack['avatars'].get(male):
            return None
        body = 0
    key = (female, male)[body]
    return key if key in pack['avatars'] else None


def recipe(pack, actor, background='default', border='100014', size=128, mode='play'):
    opts = manifest_options(pack, actor)
    frame = next((b for b in opts['borders'] if b['id']==border), None)
    if (not frame or background not in opts['backgrounds'] or type(size)!=int
            or size not in (128,256) or mode not in ['play','still',*frame['actions']]):
        raise ValueError('Unsupported combination')
    if mode=='play' and not opts['portrait_animated'] and frame['default']=='settled':
        mode='still'
    spec = dict(actor=actor, background=background, border=border, size=size, mode=mode)
    item = pack['avatars'][actor]
    keys = list(item.get('foreground',[]))
    if item.get('prepared_bases'):
        keys.append(item['prepared_bases'][background])
    else:
        keys.extend([item['backgrounds'][background],item['portrait']])
    clip = None
    if mode in frame['actions']:
        clip = (pack['border_entrances'] if mode=='vx_in' else pack['border_actions'][mode])[border]
        keys.append(clip['layer'])
    else:
        keys.append(item['borders'].get(border) or item['settled_borders'][border])
    identity = ['webp-v1-q82',spec,item['durations_ms'],item['loop'],item.get('still_sample'),item.get('endpoint_proof_sha256'),clip,
                [pack['layers'][key]['sha256'] for key in keys]]
    return digest(json.dumps(identity,sort_keys=True).encode()),spec


def render(folder, spec):
    from .renderer import render_webp
    mode = spec['mode']
    return render_webp(folder,spec['actor'],spec['background'],spec['border'],
                       animated=mode!='still',max_side=spec['size'],quality=82,
                       border_action=None if mode in ('play','still') else mode)
