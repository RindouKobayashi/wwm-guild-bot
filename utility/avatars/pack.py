"""Only the reviewed manifest and preview set belong in Git."""
import hashlib
import math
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
    # This receipt is independent of the asset manifest so existing packs stay usable.
    appearance = folder/'border-selection.json'
    if appearance.is_file():
        policy = json.loads(appearance.read_bytes())
        if policy['catalog_sha256'] == revision:
            if policy['carousel_open_in_reviewed_build'] is not False:
                raise ValueError('Unverified avatar border selection policy')
            pack['border_selection'] = policy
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


def chat_head(message):
    """The nested snapshot is authoritative, older messages only have head_id."""
    data = message.get('head_data')
    data = dict(data) if isinstance(data, dict) else {}
    body = message.get('body_type')
    head, body = normalize(data.get('head'), body)
    if not head:
        head, body = normalize(message.get('head_id'), message.get('body_type'))
    data.setdefault('back_color', message.get('head_back_color'))
    return head, body, data


def normalize_transform(raw, actor):
    if not isinstance(raw, dict):
        return None
    if 'head' in raw and normalize(raw['head'], None)[0] != actor.split('-')[0]:
        return None
    defaults = dict(scale_x=1, scale_y=1, x=0, y=0, rotation=0)
    out = {}
    for key, default in defaults.items():
        value = raw.get(key, default)
        if type(value) not in (float, int) or not -360 <= value <= 360 or not math.isfinite(value):
            return None
        out[key] = round(float(value), 6) or 0.0
    for axis in ('x', 'y'):
        scale = out['scale_'+axis]
        if not 1 <= scale <= 10 or abs(out[axis]) > (scale-1)/2 + .001:
            return None
    out['rotation'] %= 360
    return out if out != defaults else None


def equipped(pack, actor, data, background, border):
    data = data if isinstance(data, dict) else {}
    item = pack['avatars'][actor]
    color = str(data.get('back_color'))
    background = {'0':'default', '1':'black'}.get(color, background)
    if background not in item['backgrounds']:
        background = 'default'
    known = set(item['borders']) | set(item.get('settled_borders', {})) | {'0'}
    if 'border_selection' in pack:
        # The installed game's carousel date gate is closed. It reads single_frame
        # and clears the border if its table row is absent; it never substitutes art.
        # Retain the bot's configured fallback only when no appearance was supplied.
        if any(key in data for key in ('head', 'single_frame', 'frames', 'carousel_enabled')):
            selected = str(data.get('single_frame'))
            border = selected if selected in known else '0'
    else:
        # Preserve legacy behavior for a pack without a matching game-rule receipt.
        frames = data.get('frames')
        choices = list(frames[:32]) if str(data.get('carousel_enabled'))=='2' and isinstance(frames,list) else []
        choices.append(data.get('single_frame'))
        border = next((str(v) for v in choices if str(v) in known), border)
    if border not in known:
        border = '100014'
    return background, border, normalize_transform(data.get('head_transform'), actor)


def recipe(pack, actor, background='default', border='100014', size=128, mode='play', transform=None):
    opts = manifest_options(pack, actor)
    frame = next((b for b in opts['borders'] if b['id']==border), None)
    if border=='0':
        frame = dict(actions=[], default='settled')
    if (not frame or background not in opts['backgrounds'] or type(size)!=int
            or size not in (128,256) or mode not in ['play','still',*frame['actions']]):
        raise ValueError('Unsupported combination')
    if mode=='play' and not opts['portrait_animated'] and frame['default']=='settled':
        mode='still'
    spec = dict(actor=actor, background=background, border=border, size=size, mode=mode)
    if transform is not None:
        clean = normalize_transform(transform, actor)
        if not clean:
            raise ValueError('Invalid portrait adjustment')
        spec['transform'] = clean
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
    elif border!='0':
        keys.append(item['borders'].get(border) or item['settled_borders'][border])
    identity = ['webp-v1-q82',spec,item['durations_ms'],item['loop'],item.get('still_sample'),item.get('endpoint_proof_sha256'),clip,
                [pack['layers'][key]['sha256'] for key in keys]]
    return digest(json.dumps(identity,sort_keys=True).encode()),spec


def render(folder, spec, on_first=None):
    from .renderer import render_webp
    mode = spec['mode']
    return render_webp(folder,spec['actor'],spec['background'],spec['border'],
                       animated=mode!='still',max_side=spec['size'],quality=82,
                       transform=spec.get('transform'), on_first=on_first,
                       border_action=None if mode in ('play','still') else mode)
