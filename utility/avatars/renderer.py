"""Compose prepared avatar layers into WebP using only Pillow."""

import argparse
import math
from contextlib import ExitStack, contextmanager
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path

from PIL import Image, ImageChops, features


MAX_SIDE = 512
MAX_FRAMES = 1201
MAX_PLAYBACK_MS = 45_000
MAX_DECODED_PIXELS = 320_000_000
MAX_ASSET_BYTES = 384 * 1024 * 1024
MAX_BUFFERED_BYTES = 48 * 1024 * 1024
MAX_MANIFEST_BYTES = 1024 * 1024
LAYER_SAMPLE_MS = 100
BORDER_ACTIONS = ('vx_in','vx_out','vx_dati_in')


def lossless_webp_samples(image, count):
    """Read a lossless layer measured in fixed source-sample intervals."""
    if image.n_frames < 2 or image.info.get('loop') != 1:
        raise ValueError('Invalid lossless avatar animation layer')
    empty = Image.new('RGBA', image.size)
    visible_alpha = [0] + [255] * 255
    frame_index, first, end, frame = -1, 0, 0, None

    def sample(index):
        nonlocal frame_index, first, end, frame
        wanted = min(index, count - 1)
        if wanted < first:
            frame_index, first, end = -1, 0, 0
        while wanted >= end:
            frame_index += 1
            if frame_index >= image.n_frames:
                raise ValueError('Lossless avatar layer ended before its declared samples')
            image.seek(frame_index)
            image.load()
            delay = image.info.get('duration', 0)
            if type(delay) is not int or delay <= 0 or delay % LAYER_SAMPLE_MS:
                raise ValueError('Invalid lossless avatar layer clock')
            first, end = end, end + delay // LAYER_SAMPLE_MS
            if end > count or (end == count) != (frame_index == image.n_frames - 1):
                raise ValueError('Lossless avatar layer sample count changed')
            rendered = image.convert('RGBA')
            frame = Image.composite(rendered, empty, rendered.getchannel('A').point(visible_alpha))
        return frame

    return sample


@contextmanager
def read_layer(root, entry, canvas, budget=None):
    path = (root / entry['file']).resolve()
    if not path.is_relative_to(root) or not 0 < path.stat().st_size <= MAX_ASSET_BYTES:
        raise ValueError('Invalid avatar layer path or size')
    with path.open('rb') as source, ExitStack() as buffers:
        # Decode the exact bytes we hashed. Keep large layers streaming on the Pi.
        size = path.stat().st_size
        if budget is not None and 0 < size <= budget[0]:
            raw = source.read(size + 1)
            if len(raw) != size:
                raise ValueError(f'Avatar layer changed: {path.name}')
            budget[0] -= size
            digest = sha256(raw)
            source = buffers.enter_context(BytesIO(raw))
            del raw
        else:
            digest = sha256()
            for chunk in iter(lambda: source.read(1024*1024), b''):
                digest.update(chunk)
        if digest.hexdigest() != entry['sha256']:
            raise ValueError(f'Avatar layer changed: {path.name}')
        source.seek(0)
        with Image.open(source) as image:
            if path.suffix == '.webp':
                if image.format != 'WEBP' or image.size != canvas:
                    raise ValueError(f'Unexpected avatar layer format or dimensions: {path.name}')
                yield lossless_webp_samples(image, entry['frames'])
                return
            if (image.format != 'PNG' or image.size != canvas or image.n_frames != entry['frames']
                    or image.info.get('default_image')):
                raise ValueError(f'Unexpected avatar layer format or dimensions: {path.name}')
            last_index, last_frame = None, None

            def sample(index):
                nonlocal last_index,last_frame
                wanted = min(index,image.n_frames-1)
                if wanted != last_index:
                    image.seek(wanted)
                    last_frame = image.convert('RGBA')
                    last_index = wanted
                return last_frame

            yield sample


def prepare_overlay(foreground, size):
    """Compute the visible rectangle and transmission once per layer sample."""
    box = None
    if size == foreground.size:
        # Include hidden RGB as well as alpha to preserve the exact integer result.
        alpha = foreground.getchannel('A').getbbox()
        rgb = foreground.convert('RGB').getbbox()
        if alpha is not None and rgb is not None:
            box = (min(alpha[0], rgb[0]), min(alpha[1], rgb[1]),
                   max(alpha[2], rgb[2]), max(alpha[3], rgb[3]))
        else:
            box = alpha or rgb
        if box is None:
            return None
        if box == (0, 0, *foreground.size):
            box = None
        else:
            foreground = foreground.crop(box)
    inverse_alpha = ImageChops.invert(foreground.getchannel('A'))
    transmission = Image.merge('RGBA', (inverse_alpha,)*4)
    return box, foreground, transmission


def apply_overlay(original, overlay):
    if overlay is None:
        return original.copy()
    box, foreground, transmission = overlay
    background = original.crop(box) if box is not None else original
    result = ImageChops.add(foreground, ImageChops.multiply(background, transmission))
    if box is not None:
        background = original.copy()
        background.paste(result, box)
        return background
    return result


def over(background, foreground):
    """Composite premultiplied RGBA readbacks using integer arithmetic."""
    return apply_overlay(background, prepare_overlay(foreground, background.size))


class CompositedFrames(Image.Image):
    """Expose the layer samples to Pillow as one seekable, lazy image sequence."""

    def __init__(self, samples, count):
        super().__init__()
        self.samples = samples
        self.n_frames = count
        self.first = samples(0)
        self._size = self.first.size
        if hasattr(self, '_mode'):
            self._mode = 'RGBA'
        else:
            self.mode = 'RGBA'
        self.index = 0
        self.im = self.first.im

    def seek(self, index):
        if not 0 <= index < self.n_frames:
            raise EOFError('Avatar frame is out of range')
        if index != self.index:
            frame = self.first if index == 0 else self.samples(index)
            self.im = frame.im
            self.index = index

    def tell(self):
        return self.index


def read_manifest(bundle):
    root = Path(bundle).resolve()
    manifest_path = root/'manifest.json'
    if not 0 < manifest_path.stat().st_size <= MAX_MANIFEST_BYTES:
        raise ValueError('Avatar bundle manifest exceeds the byte budget')
    manifest = json.loads(manifest_path.read_bytes())
    canvas = tuple(manifest['canvas'])
    if (manifest['schema'] != 1 or len(canvas) != 2
            or any(type(side) is not int or not 1 <= side <= MAX_SIDE for side in canvas)):
        raise ValueError('Unsupported avatar bundle or canvas')
    return root,manifest,canvas


def avatar_options(bundle, avatar):
    """Return the combinations this bundle can build for one avatar."""
    _,manifest,canvas = read_manifest(bundle)
    return manifest_options(manifest, avatar)


def manifest_options(manifest, avatar):
    canvas = manifest['canvas']
    if avatar not in manifest['avatars']:
        raise ValueError(f'Avatar variant unavailable: {avatar}')
    actor = manifest['avatars'][avatar]
    settled = actor.get('settled_borders',{})
    layers = manifest['layers']
    borders = []
    for frame,layer in sorted({**settled,**actor['borders']}.items()):
        entrance = frame in actor.get('entrance_borders',[])
        actions = ['vx_in'] if entrance else []
        actions.extend(action for action,frames in sorted(actor.get('border_actions',{}).items()) if frame in frames)
        borders.append(dict(id=frame,default='settled' if layers[layer]['frames']==1 else 'animated',
                            settled=layers[settled.get(frame,layer)]['frames']==1,entrance=entrance,actions=actions))
    delays = actor['durations_ms']
    return dict(avatar=avatar,canvas=list(canvas),portrait_animated=len(delays)>1,
                animation_pending=bool(actor.get('pending_animation_view')),
                portrait_duration_ms=sum(delays) if len(delays)>1 else None,
                backgrounds=sorted(actor['backgrounds']),borders=borders)


def portrait_transform(canvas, transform):
    """Map output pixels back into the centered, clipped game portrait.

    The game sizes the square frame to 1.387 times its portrait. Cocos
    positions are Y-up, rotation is clockwise. Pillow uses inverse mapping.
    """
    cx, cy = canvas[0]/2, canvas[1]/2
    side = 2 * round(min(canvas)/(2*1.387))
    left, top = round(cx-side/2), round(cy-side/2)
    box = (left, top, left+side, top+side)
    angle = math.radians(transform['rotation'])
    cos, sin = math.cos(angle), math.sin(angle)
    dx = side*(.5-transform['x'])
    dy = side*(.5+transform['y'])
    a,b = cos/transform['scale_x'],sin/transform['scale_x']
    d,e = -sin/transform['scale_y'],cos/transform['scale_y']
    matrix = (a,b,cx-a*dx-b*dy,d,e,cy-d*dx-e*dy)

    def apply(frame):
        # Preserve premultiplied channel values through resampling.
        pixels = Image.merge('RGBa',frame.split()).transform(
            (side,side),Image.Transform.AFFINE,matrix,Image.Resampling.BILINEAR)
        result = Image.new('RGBA',canvas)
        result.paste(Image.merge('RGBA',pixels.split()),box)
        return result
    return apply


def render_webp(bundle, avatar, background, border, *, animated=True, quality=82, lossless=False,
                max_side=None, border_entrance=False, settled_border=False, border_action=None,
                cancelled=None, transform=None, on_first=None):
    """Return attachment bytes without writing, network access or native rendering."""
    if not features.check('webp'):
        raise RuntimeError('This Pillow installation needs WebP support')
    if not 1 <= quality <= 100:
        raise ValueError('WebP quality must be between 1 and 100')
    if max_side is not None and (type(max_side) is not int or not 32 <= max_side <= MAX_SIDE):
        raise ValueError(f'WebP maximum side must be between 32 and {MAX_SIDE}')
    root,manifest,canvas = read_manifest(bundle)
    output_size = canvas
    if max_side is not None and max(canvas) > max_side:
        output_size = tuple(max(1,round(side*max_side/max(canvas))) for side in canvas)
    actor = manifest['avatars'][avatar]
    if sum((border_entrance,settled_border,border_action is not None))>1:
        raise ValueError('Choose one border playback mode')
    action = 'vx_in' if border_entrance else border_action
    if action is not None and action not in BORDER_ACTIONS:
        raise ValueError(f'Unknown border action: {action}')
    layers = manifest['layers']
    settled = actor.get('settled_borders',{})
    border_layer = (settled.get(border) if settled_border else actor['borders'].get(border))
    if border_layer is None:
        border_layer = actor['borders'].get(border) if settled_border else settled.get(border)
    if (background not in actor['backgrounds'] or (border_layer is None and border!='0')
            or settled_border and border_layer is not None and layers[border_layer]['frames']!=1):
        raise ValueError('This avatar has no prepared layer for that combination')
    if actor.get('prepared_bases'):
        order = [actor['prepared_bases'][background]]
    else:
        order = [actor['backgrounds'][background], actor['portrait']]
    delays = actor['durations_ms']
    loop = actor['loop']
    if action is not None:
        if action=='vx_in':
            available = actor.get('entrance_borders',[])
            clips = manifest.get('border_entrances',{})
        else:
            available = actor.get('border_actions',{}).get(action,[])
            clips = manifest.get('border_actions',{}).get(action,{})
        if not animated or border not in available:
            label = 'entrance' if action=='vx_in' else 'action'
            raise ValueError(f'This selection has no prepared animated border {label}')
        clip = clips[border]
        motion_delays = clip['durations_ms']
        border_layer = clip['layer']
        if len(motion_delays)<2 or len(motion_delays)!=layers[border_layer]['frames']:
            raise ValueError('Invalid border action playback clock')
        if len(delays)==1:
            delays = motion_delays
        elif delays[:len(motion_delays)]!=motion_delays:
            raise ValueError('Border action and portrait clocks do not match')
        # WebP can only loop the entire file. Play the original action once.
        loop = 1
    portrait_count = len(order)
    adjust = portrait_transform(canvas, transform) if transform else None
    if border_layer is not None:
        order.append(border_layer)
    order.extend(actor.get('foreground', []))
    if not 1 <= len(order) <= 5:
        raise ValueError('Unsupported layer count')
    # The portrait and its synchronized shell keep the measured endpoint.
    source_only = actor.get('endpoint_proof_sha256')
    body = order[0] if actor.get('prepared_bases') else order[1]
    if source_only is not None and (not isinstance(source_only,str) or len(source_only)!=64
            or any(c not in '0123456789abcdef' for c in source_only)
            or len(delays)<2 or layers[body]['frames'] != len(delays)+1):
        raise ValueError('Invalid measured loop endpoint')
    synchronized = {body,*actor.get('foreground',[])} if source_only else set()
    if (not 1 <= len(delays) <= MAX_FRAMES or any(type(ms) is not int or not 1 <= ms <= 1000 for ms in delays)
            or sum(delays) > MAX_PLAYBACK_MS or any(not 1 <= layers[key]['frames'] <= len(delays)+(key in synchronized)
                for key in order)):
        raise ValueError('Invalid avatar playback clock')
    count = len(delays) if animated else 1
    if count * canvas[0] * canvas[1] > MAX_DECODED_PIXELS:
        raise ValueError('Avatar layers exceed the decoded pixel budget')
    still = actor.get('still_sample', 0)
    if type(still) is not int or not 0 <= still < len(delays):
        raise ValueError('Invalid saved portrait sample')
    with ExitStack() as stack, BytesIO() as destination:
        budget = [MAX_BUFFERED_BYTES]
        assets = [stack.enter_context(read_layer(root,layers[key],canvas,budget)) for key in order]
        fixed = {i: prepare_overlay(assets[i](0), canvas) for i in range(1, len(order))
                 if count > 1 and layers[order[i]]['frames'] == 1}

        def compose(index):
            if cancelled is not None and cancelled():
                raise InterruptedError('Preview cancelled')
            combined = assets[0](index)
            for i in range(1, len(assets)):
                if adjust and i==portrait_count:
                    combined = adjust(combined)
                combined = (apply_overlay(combined, fixed[i]) if i in fixed
                            else over(combined, assets[i](index)))
            if adjust and len(assets)==portrait_count:
                combined = adjust(combined)
            premultiplied = Image.merge('RGBa', combined.split())
            if output_size != canvas:
                premultiplied = premultiplied.resize(output_size, Image.Resampling.LANCZOS)
            return premultiplied.convert('RGBA')

        options = dict(format='WEBP', quality=quality, method=1, lossless=lossless)
        if count > 1:
            image = CompositedFrames(compose, count)
            if on_first:
                with BytesIO() as preview:
                    image.first.save(preview, **options)
                    on_first(preview.getvalue())
            options.update(save_all=True, duration=delays, loop=loop)
        else:
            image = compose(0 if animated else still)
        image.save(destination, **options)
        return destination.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('bundle', type=Path)
    parser.add_argument('avatar')
    parser.add_argument('background',nargs='?')
    parser.add_argument('border',nargs='?')
    parser.add_argument('output',type=Path,nargs='?')
    parser.add_argument('--options',action='store_true',help='List available backgrounds and border modes for the variant')
    parser.add_argument('--still', action='store_true')
    motion = parser.add_mutually_exclusive_group()
    motion.add_argument('--border-entrance',action='store_true',help='Play the original border entrance once')
    motion.add_argument('--border-action',choices=BORDER_ACTIONS,help='Play an authored border action once')
    motion.add_argument('--settled-border',action='store_true',help='Hold the original border at its settled pose')
    parser.add_argument('--quality', type=int, default=82)
    parser.add_argument('--max-side', type=int, help='Downsize the image while preserving frame timing')
    parser.add_argument('--lossless', action='store_true')
    args = parser.parse_args()
    if args.options:
        if any(value is not None for value in (args.background,args.border,args.output)):
            parser.error('List options with only the bundle and avatar variant')
        try:
            print(json.dumps(avatar_options(args.bundle,args.avatar),indent=2))
        except (OSError,ValueError) as error:
            parser.error(str(error))
        return
    if any(value is None for value in (args.background,args.border,args.output)):
        parser.error('Choose a background, border and output file, or use --options')
    if args.output.suffix.lower() != '.webp' or args.output.exists():
        parser.error('Choose a new .webp output file')
    if args.still and (args.border_entrance or args.border_action):
        parser.error('A border action requires animated output')
    data = render_webp(args.bundle, args.avatar, args.background, args.border,
                       animated=not args.still, quality=args.quality, lossless=args.lossless, max_side=args.max_side,
                       border_entrance=args.border_entrance,settled_border=args.settled_border,border_action=args.border_action)
    with args.output.open('xb') as output:
        output.write(data)


if __name__ == '__main__':
    main()
