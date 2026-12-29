"""Validate observed routing only, never infer missing rows from the last layer."""
import re
def require(ok,msg):
    if not ok: raise ValueError(msg)

def routes(lines,width,total,mode,candidate=False):
    maps={};gpu={};shadow={};epochs=[];times=[];eligible=False
    for line in lines:
        if 'HX40 READ_A' in line or 'HX40 SHAPE' in line:raise ValueError('HX40 error')
        if 'HXNS head-only R4 eligible' in line:eligible=True
        if line.startswith('HX4 '):
            i,n,us,rss=map(int,line.split()[1:])
            require(us>0 and rss>0,'profile')
            times.append((i,n,us,rss))
        m=re.search(r'\b(HXNS(?:_GPU|_SHADOW)?) (\d+ .*)',line)
        if not m:continue
        tag,msg=m.groups()
        if tag=='HXNS_GPU':
            e,r,x,y,s,t,policy=map(int,msg.split())
            require((e,r) not in gpu and s!=t and min(s,t)>=0 and policy=={'serial62':1,'mix62':2}.get(mode),'GPU')
            gpu[e,r]=(x,y)
        elif tag=='HXNS_SHADOW':
            e,r,x,s=map(int,msg.split())
            require((e,r) not in shadow and mode=='shadow','shadow')
            shadow[e,r]=(x,s)
        else:
            fields=msg.split()
            require(len(fields)==7,'malformed')
            e,l,r,n,count=map(int,fields[:5])
            ids,slots=[tuple(map(int,f.split(','))) for f in fields[5:]]
            key=e,l,r
            require(key not in maps and 0<=l<40 and 0<=r<n<=width,str(key))
            require(len(ids)==len(set(ids))==8 and min(ids)>=0 and max(ids)<256,'bad top8 '+str(key))
            require(count==(6 if l==0 and mode!='shadow' else 8),'wrong backend '+str(key))
            require(len(slots)==8 and len(set(slots[:count]))==count and min(slots[:count])>=0
                    and slots[count:]==(-1,)*(8-count),'bad slots '+str(key))
            if e not in epochs:epochs.append(e)
            maps[key]=(ids,slots,n)
    require(eligible==candidate,'R4 eligibility mismatch')
    expected=[(i,min(width,total-i)) for i in range(0,total,width)]
    require([(i,n) for i,n,_,_ in times]==expected,'profiling coverage')
    require(len(epochs)==len(expected) and epochs==sorted(epochs),'epoch coverage')
    result=[]
    for e,(i,n) in zip(epochs,expected):
        for r in range(n):
            for l in range(40):
                key=e,l,r
                require(key in maps and maps[key][2]==n,'missing '+str(key))
                ids,slots,_=maps[key]
                if l==0:
                    if mode=='shadow':require(shadow.get((e,r))==(ids[7],slots[7]),'shadow not executed')
                    else:require(gpu.get((e,r))==ids[6:],'GPU join missing')
                result.append(ids)
    require(len(maps)==40*total and len(shadow)+len(gpu)==total,'extra trace')
    return result,dict(instrumented_tok_s=total*1e6/sum(t[2] for t in times),rss_peak_kib=max(t[3] for t in times))

def compare(base,other):
    require(len(base)==len(other),'length')
    for i,(a,b) in enumerate(zip(base,other)):
        require(a==b,f'first top8 divergence token={i//40} layer={i%40}')
