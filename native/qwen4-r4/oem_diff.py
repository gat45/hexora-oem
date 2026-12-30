"""Decode the tracked 74b38da patch to a NEW diff. Never materialize old .orig files."""
from pathlib import Path
import hashlib,sys

def build(source):
    raw=source.read_bytes()
    oid=hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest()
    if oid!='b9e55fa229f66b27db2cbc51739f3e978463045d':
        raise ValueError('unexpected OEM revision; check Q4_0 and fastpath settings')
    text=raw.decode('utf-16').replace('\r\n','\n').encode('cp850').decode('utf-8')
    parts=text.split('diff --git ')
    live=[s for s in parts[1:] if not s.split()[0].endswith('.orig')]
    if len(live)!=37 or len(parts)!=39:raise ValueError('unexpected patch manifest')
    return ''.join('diff --git '+s for s in live)

if __name__=='__main__':
    patch=build(Path(__file__).resolve().parents[1]/'hexora-mobiinfer-hx40-hx41-perf.patch')
    with open(sys.argv[1],'x',encoding='utf-8',newline='') as f:f.write(patch)
