"""Correlate native DSP replies and the slot epochs at synchronized HX4 boundaries."""
import math,re,struct
from routes import require

def capture(lines,width,total):
    require(width in (1,2) and 1<=total<=4096,'geometry')
    start=0
    prev_epoch=None
    last=None
    vectors=[]
    batch={}
    maps=[]
    for line in lines:
        require('HXNS_HTP_ERROR' not in line and 'HX40 READ_A' not in line and
                'HX40 SHAPE' not in line,'HTP capture error')
        if 'HXNS_HTP_W' in line:
            m=re.fullmatch(r'HXNS_HTP_W (\d+) (\d+) (\d+) (\d+)((?: [0-9a-f]{8}){8})',line)
            require(m is not None,'malformed HTP weights')
            seq,op,l,r=map(int,m.group(1,2,3,4))
            n=min(width,total-start)
            require(n>0 and 0<seq<2**64 and op<2**32 and l<40 and r<n,'weight coordinates')
            require((l,r)==divmod(len(batch),n),'weight order or gap')
            key=seq,op,r
            require(last is None or key>last,'stale HTP reply')
            if r:require(last[:2]==key[:2],'split weight pair')
            last=key
            raw=bytes.fromhex(m.group(5))
            vals=struct.unpack('>8f',raw)
            require(all(math.isfinite(x) and x>=0 for x in vals) and any(vals),'invalid HTP weights')
            batch[l,r]=raw
        elif re.search(r'\bHXNS \d+ ',line):
            maps.append(tuple(map(int,line.split('HXNS ',1)[1].split()[:4])))
        elif line.startswith('HX4 '):
            i,n,us,rss=map(int,line.split()[1:])
            require(i==start and n==min(width,total-start) and min(n,us,rss)>0,'HX4 timing')
            require(len(batch)==len(maps)==40*n,f'HTP coverage token={start} weights={len(batch)} slots={len(maps)} expected={40*n}')
            e=maps[0][0]
            require(e>0 and (prev_epoch is None or e==prev_epoch+1),'epoch')
            require(maps==[(e,l,r,n) for l in range(40) for r in range(n)],'slot alignment')
            vectors.extend(batch[l,r] for r in range(n) for l in range(40))
            start+=n
            prev_epoch=e
            maps.clear()
            batch.clear()
    require(start==total and not maps and not batch,'partial HTP trace')
    return vectors
