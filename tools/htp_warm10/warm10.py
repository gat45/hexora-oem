"""CPH2747 paired process-cold, repeated and varied prompts."""
from statistics import median
import argparse, contextlib, itertools, json, os, re, shlex, subprocess, sys, time, urllib.request, uuid
from pathlib import Path

PKG = 'com.hexora.harness'
ENV = 'files/debug_env.properties'
RUNTIME = 'files/models/qwen4-35b-a3b-q40/models/runtime.json'
COMMON = ['LLAMA_MOE_GLOBAL_POOL=0','LLAMA_MOE_CHUNK_POOL_SHARE_SLOTS=0','LLAMA_MOE_GLOBAL_SPARE_SLOTS=0',
          'LLAMA_MOE_MATMUL_SPLIT=0','LLAMA_MOE_DSP_SLOT_MAP_STAGE2=0','LLAMA_MOE_DECODE_SPLIT_OVERLAP=0',
          'LLAMA_MOE_SHARED_PF_DEC_POOL=0','LLAMA_MOE_LOOKAHEAD_PREFETCH=0','LLAMA_MOE_PREFETCH_REFRESH=0',
          'HEXORA_ALLOC_FNV=off','HEXORA_OPENCL=1','HEXORA_HX45=serial62']

def require(ok, msg):
    if not ok:
        raise ValueError(msg)

@contextlib.contextmanager
def configuration(app, path, data, uid):
    # Rename in the same directory to preserve ownership, mode and original bytes.
    old = path+'.hx47-'+uid
    status = app(f'set -e; test ! -L {path}; test ! -e {old}; test ! -L {old}; '
                 f'if test -e {path}; then test -f {path}; mv {path} {old}; echo saved; else echo absent; fi').strip()
    require(status in (b'saved',b'absent'), 'unexpected config status')
    try:
        app(f'set -Ce; umask 077; cat > {path}', data)
        require(app('cat '+path)==data, 'config mismatch')
        yield
    finally:
        if status==b'saved':
            app(f'mv -f {old} {path}')
        else:
            app('rm -f '+path)

PROMPTS=[
 'Compte de 1 a 20 en francais, separes par des virgules.',
 'Explique le cycle de l’eau en cinq phrases détaillées.',
 'Écris une fonction Python de tri par insertion et explique son coût.',
 'Raconte en cent mots une expédition au pôle Sud.',
 'Compare en détail une étoile et une planète.',
 'Décris les étapes de fabrication du pain au levain.',
 'Donne vingt villes européennes avec leur pays.',
 'Démontre pas à pas pourquoi la somme des entiers de 1 à n vaut n(n+1)/2.',
 'Imagine un dialogue de dix répliques entre deux astronautes.',
 'Décris en anglais les quatre saisons en cent mots.']

def schedule(rep):
    order=[(rep*3+i*(-1 if rep%2 else 1))%10 for i in range(10)]
    if order[0]==0: order=order[1:]+order[:1]
    cold=[('cold',[i]) for i in order]
    hot=[('native',[0,0,0]+order)]
    return (hot+cold if rep%2 else cold+hot)+[('coldprof',[i]) for i in order]+[('profile',[0,0,0]+order),('oracle',order)]

def metrics(raw):
    t=raw['timings']
    ids=raw['tokens']
    require(len(ids)==32 and all(type(i)==int and i>=0 for i in ids),'invalid IDs')
    require(t['draft_n']>0 and t['predicted_ms']>0,'missing draft or timing')
    return dict(tokens=ids,timings=t,native=32000/t['predicted_ms'],validated=31000/t['predicted_ms'])

def demand(log):
    require(not re.search('step-error|HX47 drained|invalid batch',log),'runtime error')
    groups={}
    for line in log.splitlines():
        if 'HX47W ' not in line: continue
        d={k:int(v) for k,v in re.findall(r'(\w+)=(-?\d+)',line.split('HX47W ')[1])}
        if not d['window']: continue
        group=groups.setdefault(d['epoch'],{})
        require(d['layer'] not in group,'duplicate layer')
        group[d['layer']]=d
    data=[d for group in groups.values() for d in group.values()]
    require(any(d['rows']==2 for d in data),'no verify rows')
    for group in groups.values():
        require(set(group)==set(range(40)) and len({d['rows'] for d in group.values()})==1,'coverage')
    totals={k:sum(d[k] for d in data) for k in ('unique','miss','pending','bytes','wall_ns','pread_ns')}
    return dict(**totals,epochs=len(groups),miss_pct=100*totals['miss']/totals['unique'])

def summarize(results,reps):
    cells={}
    for r in results:
        if r['phase']=='prime': continue
        key=(r['rep'],r['id'],r['arm'])
        require(key not in cells,'duplicate')
        cells[key]=r
    out=[]
    for i in range(10):
        gains=[]
        for rep in range(reps):
            c,n,p,cp,o=[cells[rep,i,a] for a in ('cold','native','profile','coldprof','oracle')]
            require(c['tokens']==n['tokens']==p['tokens']==cp['tokens']==o['tokens'],'tokens differ')
            gains.append(100*(n['validated']/c['validated']-1))
        out.append(dict(id=i,paired_pct=median(gains),**{
            a:median(cells[j,i,a]['validated'] for j in range(reps)) for a in ['cold','native']},
            cold_miss_pct=median(cells[j,i,'coldprof']['demand']['miss_pct'] for j in range(reps)),
            warm_miss_pct=median(cells[j,i,'profile']['demand']['miss_pct'] for j in range(reps))))
    repeat_control=[]
    for arm in ('native','profile'):
        for index in range(3):
            rows=[r for r in results if r['phase']=='prime' and r['arm']==arm and r['index']==index]
            require(len(rows)==reps,'missing repeated prompt')
            repeat_control.append(dict(arm=arm,index=index,validated=median(r['validated'] for r in rows),
                miss_pct=median(r['demand']['miss_pct'] for r in rows) if arm=='profile' else None))
    return dict(repeat_control=repeat_control,prompts=out,median_paired_pct=median(r['paired_pct'] for r in out),
                oracle_exact=all(r['oracle']['exact'] for r in results if r['arm']=='oracle'))

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--fork',type=Path,required=True)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--serial',default='3B15BK0067A00000')
    parser.add_argument('--adb',default='adb')
    parser.add_argument('--token-file',type=Path,required=True)
    parser.add_argument('--repeat',type=int,default=6)
    args=parser.parse_args()
    sys.path.insert(0,str(args.fork.resolve()/'tools'))
    import hx47_swiglu40
    require(args.repeat>0,'repeat')
    token=args.token_file.read_text().strip()
    def adb(*cmd,data=None):
        return subprocess.run([args.adb,'-s',args.serial,*cmd],input=data,capture_output=True,
                              check=True,timeout=40).stdout
    def app(cmd,data=None):
        return adb('shell','-T','run-as '+PKG+' sh -c '+shlex.quote(cmd),data=data)
    def stop():
        adb('shell','am','force-stop',PKG)
    require(adb('shell','getprop','ro.product.model').strip()==b'CPH2747','device')
    args.out.mkdir(parents=True,exist_ok=False)
    results=[]
    with contextlib.ExitStack() as stack:
        def forward(port):
            local=adb('forward','tcp:0','tcp:'+str(port)).decode().strip()
            require(local.isdigit(),'forward')
            stack.callback(adb,'forward','--remove','tcp:'+local)
            return 'http://127.0.0.1:'+local
        bridge,server=forward(8790),forward(8080)
        for rep in range(args.repeat):
            for session,(arm,order) in enumerate(schedule(rep)):
                folder=args.out/f'{rep}-{session}-{arm}'
                folder.mkdir()
                uid=uuid.uuid4().hex
                root=f'/data/user/0/{PKG}/files/warm-{uid}'
                env=COMMON[:-2]+['HEXORA_HX47_TRACE_FILE='+root+'.log']
                if arm in ('profile','coldprof'):
                    env+=['HEXORA_WARM_PROFILE=1','GGML_HEXAGON_PROFILE=1']
                if arm=='oracle':
                    env+=COMMON[-2:]+['HEXORA_HX47_BENCH=oracle','HEXORA_HX47_CACHE=multi',
                        'HEXORA_HX47_Q8=1','HEXORA_HX47_STAGES=1','HEXORA_HX47_TOP8='+root+'.txt']
                data=('\n'.join(env)+'\n').encode()
                (folder/'config.txt').write_bytes(data)
                stop()
                with configuration(app,RUNTIME,b'{"prefetch":0,"cache_slots":132}',uid), configuration(app,ENV,data,uid):
                    try:
                        adb('shell','am','start','-n',PKG+'/.MainActivity')
                        for _ in range(90):
                            try:
                                req=urllib.request.Request(bridge+'/qwen/status',headers={'X-Hexora-Token':token})
                                if b'port 8080' in urllib.request.urlopen(req,timeout=3).read(): break
                            except OSError: pass
                            time.sleep(.5)
                        else: raise TimeoutError('not ready')
                        key=app('cat files/backend/qwen_api.key').decode().strip()
                        def pid():
                            value=adb('shell','pidof',PKG+':qwen').decode().strip()
                            require(value.isdigit(),'qwen PID')
                            return value
                        original=pid()
                        pos=0
                        header=b''
                        for index,i in enumerate(order):
                            case=folder/f'{index:02}-{i}'
                            case.mkdir()
                            temp=re.search(rb'temperature:\s*(-?\d+)',adb('shell','dumpsys','battery'))
                            body=dict(prompt=PROMPTS[i],n_predict=32,temperature=0,seed=42,
                                      stream=False,return_tokens=True,cache_prompt=False)
                            req=urllib.request.Request(server+'/completion',data=json.dumps(body).encode(),
                                headers={'Content-Type':'application/json','Authorization':'Bearer '+key})
                            buf=urllib.request.urlopen(req,timeout=300).read()
                            (case/'response.json').write_bytes(buf)
                            phase='prime' if arm in ('native','profile') and index<3 else arm
                            require(pid()==original,'qwen restarted')
                            r=dict(pid=original,battery_c=int(temp[1])/10 if temp else None,rep=rep,id=i,arm=arm,index=index,phase=phase,**metrics(json.loads(buf)))
                            if arm in ('profile','coldprof','oracle'):
                                path=root+('.log' if arm in ('profile','coldprof') else '.txt')
                                part=app(f'tail -c +{pos+1} {path}')
                                pos+=len(part)
                                if arm in ('profile','coldprof'):
                                    (case/'layers.log').write_bytes(part)
                                    r['demand']=demand(part.decode())
                                else:
                                    if not header: header=part.splitlines(keepends=True)[0]
                                    else: part=header+part
                                    capture=case/'top8.txt'
                                    capture.write_bytes(part)
                                    r['oracle']=hx47_swiglu40.audit(capture)
                                    require(r['oracle']['q8']==1,'Q8 ignored')
                            (case/'metrics.json').write_text(json.dumps(r,indent=2))
                            results.append(r)
                            print(rep,arm,index,i,r['validated'],flush=True)
                    finally:
                        stop()
                        for ext in ('.log','.txt'):
                            src=root+ext
                            if app(f'if test -f {src}; then echo yes; fi').strip()==b'yes':
                                buf=app('cat '+src)
                                dest=folder/('runtime'+ext)
                                dest.write_bytes(buf)
                                if dest.read_bytes()==buf: app('rm -f '+src)
                    log=folder/'runtime.log'
                    if log.exists():
                        require(not re.search(b'step-error|HX47 drained|invalid batch',log.read_bytes()),'runtime error')
    summary=summarize(results,args.repeat)
    (args.out/'summary.json').write_text(json.dumps(summary,indent=2))
    return 0 if summary['oracle_exact'] else 2

if __name__=='__main__':
    sys.exit(main())
