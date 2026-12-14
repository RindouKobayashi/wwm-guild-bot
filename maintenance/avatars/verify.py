"""Exercise the installed runtime pack without connecting to Discord."""
import io
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from PIL import Image

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from utility.avatars.pack import catalog, installed, recipe, render, LIMIT


def verify(job):
    root, spec, delays = job
    data = render(root,spec)
    assert len(data)<=LIMIT
    with Image.open(io.BytesIO(data)) as im:
        assert im.size==(128,128)
        assert im.n_frames>1
        elapsed=0
        for i in range(im.n_frames):
            im.seek(i)
            im.load()
            elapsed+=im.info['duration']
        assert elapsed==sum(delays),(spec,elapsed,sum(delays))
    return len(data)


if __name__=='__main__':
    revision,p=catalog()
    root=installed(revision)
    if not root:
        sys.exit('Install the runtime pack before verifying animations.')
    jobs=[(root,recipe(p,k)[1],a['durations_ms']) for k,a in p['avatars'].items() if len(a['durations_ms'])>1]
    with ProcessPoolExecutor(max_workers=3) as pool:
        sizes=list(pool.map(verify,jobs))
    print(len(sizes),'animations, maximum WebP bytes',max(sizes))
