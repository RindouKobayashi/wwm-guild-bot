"""Single disposable encoder, with no Discord or panel configuration."""
import json
import sys
from pathlib import Path
from .pack import render, LIMIT

def send_preview(data):
    sys.stdout.buffer.write(len(data).to_bytes(4,'big') + data)
    sys.stdout.buffer.flush()


if __name__=='__main__':
    spec = json.loads(sys.argv[2])
    if spec['mode']=='still':
        send_preview(b'')
    data = render(Path(sys.argv[1]), spec, on_first=send_preview)
    if len(data)>LIMIT and spec['size']==256:
        data = render(Path(sys.argv[1]), dict(spec,size=128))
    if 0 < len(data) <= LIMIT:
        sys.stdout.buffer.write(data)
