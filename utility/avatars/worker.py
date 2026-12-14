"""Single disposable encoder, with no Discord or panel configuration."""
import json
import sys
from pathlib import Path
from .pack import render, LIMIT

if __name__=='__main__':
    spec = json.loads(sys.argv[2])
    data = render(Path(sys.argv[1]), spec)
    if len(data)>LIMIT and spec['size']==256:
        data = render(Path(sys.argv[1]), dict(spec,size=128))
    if 0 < len(data) <= LIMIT:
        sys.stdout.buffer.write(data)
