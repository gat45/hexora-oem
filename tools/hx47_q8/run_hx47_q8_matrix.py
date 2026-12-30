"""CPH2747 cold diagnostic matrix. Requires the merged APK already installed."""
import argparse, contextlib, itertools, json, os, re, shlex, subprocess, sys, time, urllib.request, uuid
from pathlib import Path

PKG = 'com.hexora.harness'
ENV = 'files/debug_env.properties'
RUNTIME = 'files/models/qwen4-35b-a3b-q40/models/runtime.json'
COMMON = ['LLAMA_MOE_GLOBAL_POOL=0','LLAMA_MOE_CHUNK_POOL_SHARE_SLOTS=0','LLAMA_MOE_GLOBAL_SPARE_SLOTS=0',
          'LLAMA_MOE_MATMUL_SPLIT=0','LLAMA_MOE_DSP_SLOT_MAP_STAGE2=0','LLAMA_MOE_DECODE_SPLIT_OVERLAP=0',
          'LLAMA_MOE_SHARED_PF_DEC_POOL=0','LLAMA_MOE_LOOKAHEAD_PREFETCH=0','LLAMA_MOE_PREFETCH_REFRESH=0',
          'HEXORA_ALLOC_FNV=off','HEXORA_OPENCL=1','HEXORA_HX45=serial62']

CASES = [('htp',0,0)] + [('oracle',q,s) for q,s in itertools.product(range(2),repeat=2)]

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

def analyze(folder, arm, q, s):
    from hx47_replay import read_capture
    from hx47_swiglu40 import audit
    path = folder/'top8.txt'
    raw = json.loads((folder/'response.json').read_bytes())
    log = (folder/'runtime.log').read_text()
    require('HX47P ' in log and not re.search('step-error|HX47 drained|invalid batch',log),'runtime error or missing trace')
    cap = read_capture(path)
    require(cap['arm']==arm and 2 in cap['widths'],'wrong arm or no two-row graph')
    lines = path.read_text().splitlines()
    profiles = [line for line in lines if line.startswith('HX47P ')]
    require(len(profiles)==40*len(cap['widths']), 'coverage')
    if arm=='oracle':
        require(all(f' q8={q} stages={s}' in line for line in profiles),'effective switches differ')
    require(sum(line.startswith('HX47S ') for line in lines)==s*200*sum(cap['widths']), 'stage coverage')
    stage = audit(path) if s else None
    require(not stage or stage['q8']==q,'Q8 mismatch')
    t = raw['timings']
    ids = raw['tokens']
    require(t['draft_n']>0 and len(ids)==32 and all(type(i)==int and i>=0 for i in ids),'draft or IDs')
    require(t['predicted_ms']>0,'duration')
    return dict(arm=arm,q8=q,stages=s,tokens=ids,widths=cap['widths'],profile=cap['profile'],
                stage_report=stage, timings=t, diagnostic_tps=(len(ids)-1)*1000/t['predicted_ms'],
                exact=cap['profile'].get('unequal',0)==0 and (not stage or stage['exact']))

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--fork',type=Path,required=True)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--serial',default='3B15BK0067A00000')
    parser.add_argument('--adb',default='adb')
    parser.add_argument('--token-file',type=Path,required=True)
    parser.add_argument('--repeat',type=int,default=1)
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
            for arm,q,s in CASES:
                name=f'{rep}-{arm}-q{q}-s{s}'
                folder=args.out/name
                folder.mkdir()
                uid=uuid.uuid4().hex
                root=f'/data/user/0/{PKG}/files/hx47-{uid}'
                env=COMMON+[f'HEXORA_HX47_BENCH={arm}', 'HEXORA_HX47_CACHE=multi',
                    f'HEXORA_HX47_Q8={q}',f'HEXORA_HX47_STAGES={s}','GGML_HEXAGON_PROFILE=1',
                    'HEXORA_HX47_TRACE_FILE='+root+'.log','HEXORA_HX47_TOP8='+root+'.txt']
                data=('\n'.join(env)+'\n').encode()
                (folder/'config.txt').write_bytes(data)
                stop()
                try:
                    with configuration(app,RUNTIME,b'{"prefetch":0,"cache_slots":132}',uid), \
                         configuration(app,ENV,data,uid):
                        try:
                            adb('shell','am','start','-n',PKG+'/.MainActivity')
                            for _ in range(90):
                                try:
                                    req=urllib.request.Request(bridge+'/qwen/status',headers={'X-Hexora-Token':token})
                                    if b'port 8080' in urllib.request.urlopen(req,timeout=3).read():
                                        break
                                except OSError:
                                    pass
                                time.sleep(.5)
                            else:
                                raise TimeoutError('not ready')
                            key=app('cat files/backend/qwen_api.key').decode().strip()
                            body=dict(prompt='Compte de 1 a 20 en francais, separes par des virgules.',
                                      n_predict=32,temperature=0,seed=42,stream=False,return_tokens=True,cache_prompt=False)
                            req=urllib.request.Request(server+'/completion',data=json.dumps(body).encode(),
                                headers={'Content-Type':'application/json','Authorization':'Bearer '+key})
                            (folder/'response.json').write_bytes(urllib.request.urlopen(req,timeout=300).read())
                        finally:
                            stop()
                            for ext,dest in [('.log','runtime.log'),('.txt','top8.txt')]:
                                src=root+ext
                                if app(f'if test -f {src}; then echo yes; fi').strip()==b'yes':
                                    buf=app('cat '+src)
                                    (folder/dest).write_bytes(buf)
                                    if buf and (folder/dest).read_bytes()==buf:
                                        app('rm -f '+src)
                    record=analyze(folder,arm,q,s)
                except (ValueError,KeyError,IndexError,FileNotFoundError,TimeoutError) as e:
                    record=dict(error=str(e),exact=False)
                record['case']=name
                results.append(record)
                (folder/'report.json').write_text(json.dumps(record,indent=2))
                print(name,record.get('error',record['exact']),flush=True)
    same=all(x.get('tokens') and x['tokens']==results[0].get('tokens') for x in results)
    (args.out/'matrix.json').write_text(json.dumps(dict(same_tokens=same,results=results),indent=2))
    return 0 if same and all(x['exact'] for x in results) else 2

if __name__=='__main__':
    sys.exit(main())
