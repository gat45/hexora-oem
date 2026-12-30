"""Validate observed routing only, never infer missing rows from the last layer."""
import math,re
def require(ok,msg):
    if not ok: raise ValueError(msg)

def routes(lines,width,total,mode,candidate=False,slots_capacity=256):
    require(width in (1,2) and 1<=total<=4096 and mode in ('control','shadow','serial62','mix62'),'geometry')
    require(slots_capacity>=8 and slots_capacity<=256,'capacities')
    maps={};gpu={};shadow={};epochs=[];times=[];eligible=False
    last_key=None
    shadow_num={};pending_shadow=None
    for line in lines:
        if 'HX40 READ_A' in line or 'HX40 SHAPE' in line:raise ValueError('HX40 error')
        if 'HXNS head-only R4 eligible' in line:eligible=True
        if line.startswith('HX4 '):
            i,n,us,rss=map(int,line.split()[1:])
            require(us>0 and rss>0,'profile')
            times.append((i,n,us,rss))
        if 'HX45 shadow ' in line:
            m=re.search(r'HX45 shadow layer=(\d+) rank=7 row=(\d+) id=(\d+) slot=(\d+) '
                        r'max_abs=([^ ]+) rel_l2=([^ ]+) weight_write_bytes=(\d+)(?=\s|$)',line)
            require(bool(m),'malformed shadow')
            layer,row=map(int,m.group(1,2))
            id_,slot=map(int,m.group(3,4))
            try:
                ma=float(m.group(5));rl=float(m.group(6))
            except ValueError:
                raise ValueError('shadow numeric')
            wb=int(m.group(7))
            require(layer==0 and wb==0 and math.isfinite(ma) and math.isfinite(rl) and
                    0.0<=ma<=0.05 and 0.0<=rl<=0.05,'shadow numeric bounds')
            require(pending_shadow is not None,'orphan shadow numeric')
            e,r,exp_ids,exp_slots=pending_shadow
            require((e,r) not in shadow_num and r==row and id_==exp_ids and slot==exp_slots,
                    'shadow numeric mismatch')
            shadow_num[e,r]=(ma,rl)
            pending_shadow=None
            continue
        m=re.search(r'\b(HXNS(?:_GPU|_SHADOW)?) (\d+ .*)',line)
        if not m:continue
        tag,msg=m.groups()
        if tag=='HXNS_GPU':
            e,r,x,y,s,t,policy,gpu_cap=map(int,msg.split())
            require(gpu_cap in (2,32),'GPU capacity')
            require(0<=x<256 and 0<=y<256 and x!=y,'GPU ids')
            require(0<=s<gpu_cap and 0<=t<gpu_cap and s!=t,'HX47 invalid GPU slots')
            require((e,r) not in gpu and policy=={'serial62':1,'mix62':2}.get(mode),'GPU')
            require(mode in ('serial62','mix62'),'GPU mode')
            gpu[e,r]=(x,y)
        elif tag=='HXNS_SHADOW':
            e,r,x,s=map(int,msg.split())
            require(mode=='shadow' and 0<=x<256 and 0<=s<slots_capacity,'shadow')
            require((e,r) not in shadow,'shadow duplicate')
            require(pending_shadow is None,'nested shadow')
            pending_shadow=(e,r,x,s)
            shadow[e,r]=(x,s)
        else:
            fields=msg.split()
            require(len(fields)==7,'malformed')
            e,l,r,n,count=map(int,fields[:5])
            ids,slots=[tuple(map(int,f.split(','))) for f in fields[5:]]
            key=e,l,r
            require(last_key is None or key>last_key,'trace order')
            last_key=key
            require(key not in maps and 0<=l<40 and 0<=r<n<=width,str(key))
            require(len(ids)==len(set(ids))==8 and min(ids)>=0 and max(ids)<256,'bad top8 '+str(key))
            require(count==(6 if l==0 and mode in ('serial62','mix62') else 8),'wrong backend '+str(key))
            require(len(slots)==8 and len(set(slots[:count]))==count and
                    min(slots[:count])>=0 and max(slots[:count])<slots_capacity and
                    slots[count:]==(-1,)*(8-count),'bad slots '+str(key))
            if e not in epochs:epochs.append(e)
            maps[key]=(ids,slots,n)
    require(pending_shadow is None,'shadow numeric missing')
    require(eligible==candidate,'R4 eligibility mismatch')
    expected=[(i,min(width,total-i)) for i in range(0,total,width)]
    require([(i,n) for i,n,_,_ in times]==expected,'profiling coverage')
    require(len(epochs)==len(expected) and all(e>0 for e in epochs) and
            all(epochs[i]==epochs[i-1]+1 for i in range(1,len(epochs))),'epoch continuity')
    result=[]
    for e,(i,n) in zip(epochs,expected):
        for r in range(n):
            for l in range(40):
                key=e,l,r
                require(key in maps and maps[key][2]==n,'missing '+str(key))
                ids,slots,_=maps[key]
                if l==0 and mode!='control':
                    if mode=='shadow':
                        require(shadow.get((e,r))==(ids[7],slots[7]),'shadow not executed')
                        require((e,r) in shadow_num,'shadow numeric missing')
                    else:
                        require(gpu.get((e,r))==ids[6:],'GPU join missing')
                result.append(ids)
    require(len(maps)==40*total and len(shadow)+len(gpu)==(0 if mode=='control' else total),'extra trace')
    require(set(shadow_num)==set(shadow),'shadow numeric count')
    return result,dict(instrumented_tok_s=total*1e6/sum(t[2] for t in times),rss_peak_kib=max(t[3] for t in times))

def compare(base,other):
    require(len(base)==len(other),'length')
    for i,(a,b) in enumerate(zip(base,other)):
        require(a==b,f'first top8 divergence token={i//40} layer={i%40}')

