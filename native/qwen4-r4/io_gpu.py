"""python io_gpu.py SINGLE_PROCESS_LOG. No summed row wait or inferred errno."""
import re,sys,json
from routes import require

def summarize(lines):
    cache={};joins={};io={};build=None
    for line in lines:
        if 'HX40 READ_A' in line or 'HX40 SHAPE' in line:raise ValueError('HX40')
        tag=next((x for x in ('HX47 cache epoch=','HX47 joined layer=','q4io-round schema=') if x in line),None)
        if not tag:continue
        d=dict(re.findall(r'(\w+)=(\S+)',line[line.index(tag):]))
        def number(k):
            require(d[k].isdigit(),k)
            return int(d[k])
        if tag.startswith('q4'):
            require(number('schema')==1 and number('layers')==40,'IO coverage')
            key=d['kind'],number('round')
            if build is None:build=d['apk_sha']
            require(build==d['apk_sha'] and key not in io and key[0] in ('decode','prefill'),'mixed IO')
            io[key]=number('direct_ok'),number('direct_fallback'),number('copy_bytes')
            continue
        key=number('epoch'),number('row')
        if tag.startswith('HX47 cache'):
            hits=number('hits')
            require(key not in cache and hits+number('misses')==2 and number('capacity') in (2,32),'cache')
            cache[key]=hits
        else:
            require(key not in joins and number('layer')==0 and key[1]<number('rows')<=2,'join')
            joins[key]=number('rows'),number('wait_us'),max(0,number('complete_us')-number('htp_window_end_us'))
    require(io or joins,'no measurements')
    require(cache.keys()==joins.keys(),'incomplete HX47')
    out={}
    if joins:
        elapsed=tail=0
        epochs=sorted(set(e for e,r in joins))
        require(epochs[-1]-epochs[0]+1==len(epochs),'epoch gap')
        for e in epochs:
            n=joins[e,0][0]
            rows=[joins[e,j] for j in range(n)]
            require(all(x[0]==n for x in rows) and (e,n) not in joins,'row gap')
            elapsed+=max(x[1] for x in rows)
            tail+=max(x[2] for x in rows)
        out.update(epochs=len(epochs),gpu_hit_pct=50*sum(cache.values())/len(cache),
                   join_inclusive_us=elapsed,gpu_finish_after_htp_us=tail)
    for kind in ('decode','prefill'):
        records=[v for (k,i),v in io.items() if k==kind]
        if records:
            ok,fb,copy=map(sum,zip(*records))
            out[kind]=dict(rounds=len(records),direct_ok=ok,direct_fallback=fb,
                           direct_success_pct=100*ok/(ok+fb) if ok+fb else None,copy_bytes=copy)
    return out

if __name__=='__main__':
    with open(sys.argv[1]) as f:print(json.dumps(summarize(f),indent=2))
