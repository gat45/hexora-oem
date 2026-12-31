"""HX52 guarded cold C0 device experiment and offline decision replay."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import subprocess
import os
import sys
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/'hx51'))
import hx51 as host
from hx51 import hx, need


def _blood_exe(path):
    import re as _re
    if os.name != 'nt':
        return [str(path.resolve())]
    p = str(path.resolve())
    if _re.match(r'^[A-Za-z]:\\', p):
        p = '/mnt/' + p[0].lower() + '/' + p[3:].replace('\\', '/')
    return ['wsl.exe', '--', p]

def policy():
    s = subprocess.check_output(_blood_exe(HERE/'hx52'), text=True, timeout=5).strip()
    need(re.fullmatch('[012]{169}',s), 'bad Blood table')
    return s


def audit(text, table, expected=None):
    """Independently replay integer EWMA and quarantine by (layer,rows)."""
    state, seen = {}, set()
    attempted, used, elapsed = Counter(), Counter(), Counter()
    layers = set()
    for line in text.splitlines():
        p = line.split()
        need(p and p[0]=='HX52', 'unexpected decision trace')
        d = dict(t.split('=',1) for t in p[1:])
        need(len(d)==len(p)-1==10, 'decision fields')
        e,l,n,idx,ch,out,exact,window,collect,dt = (int(d[k]) for k in
            'epoch layer rows index choice used exact window_us collect_us elapsed_us'.split())
        key=e,l,n
        need(key not in seen and 0<=l<40 and n in (1,2), f'bad layer key {key}')
        seen.add(key)
        layers.add(l)
        need(window>=0 and collect>=0 and dt==window+collect, f'bad timing {key}')
        c=state.setdefault((l,n),dict(times=[0,0,0],blocked=set(),visits=0))
        times=c['times']
        def bucket(i):
            if i in c['blocked']:
                return 11
            if not times[i]:
                return 12
            return min(10,10*times[i]//max(1,times[0]))
        expected_index = -1 if c['visits']%8==0 else 13*bucket(1)+bucket(2)
        want = 0 if expected_index==-1 else int(table[expected_index])
        need(idx==expected_index and ch==want and ch not in c['blocked'], f'policy drift {key}')
        need(exact in (0,1) and out==(ch if exact else 0), f'unsafe substitution {key}')
        if ch==0:
            # HTP control is always measured, never a numeric substitution.
            need(exact==0, f'control must not claim exact substitution {key}')
            old=times[0]
            times[0]=(3*old+max(1,dt)+2)//4 if old else max(1,dt)
        elif exact:
            old=times[ch]
            times[ch]=(3*old+max(1,dt)+2)//4 if old else max(1,dt)
        else:
            c['blocked'].add(ch)
        c['visits']+=1
        attempted[ch]+=1
        used[out]+=1
        elapsed[ch]+=dt
    need(layers==set(range(40)), 'incomplete 40-layer decision trace')
    if expected is not None:
        need(seen==expected,'HX52/RT2 event mismatch')
    return dict(events=len(seen),attempted=dict(attempted),used=dict(used),
                fallback=used[0]-attempted[0],elapsed_us=dict(elapsed))


def verify(folder, pi, table=None):
    base=folder/f'p{pi}'
    profile,resp=host.read_profile(base,True)
    need(resp['prompt']==hx.PROMPTS[pi], 'wrong prompt')
    oracle=host.Replay()
    oracle.prompt(base,'C0')
    oracle.check(host.VERIFIER)
    native=(folder/'qwen.log').read_text(encoding='utf-8')
    hx.active('C0',native)
    env=json.loads((folder/'requested.json').read_text())
    need('LLAMA_MOE_PREFILL_PROTECT_DECODE=0' in env,'C6 not disabled')
    need(all(f'{k}={v}' in env for k,v in host.ENV[0].items() if table is None),
         'bad control flags')
    info=dict(validated_tps=profile['validated_tps'],events=profile['audit']['events'])
    if table is not None:
        need('HEXORA_HX52_TABLE='+table in env, 'policy provenance')
        need(all(f'{k}={v}' in env for k,v in GUARDED.items()),'bad graph settings')
        rows=[]
        for line in base.with_suffix('.txt').read_text().splitlines():
            if line.startswith('RT2 '):
                p=line.split()
                rows.append((int(p[1]),int(p[2]),int(p[3]),p[5]))
        complete={ep for ep,layer,r,w in rows if w=='1' and layer!=39}
        # Exclude isolated layer-39 prefill-gating epochs (no 40-layer pass).
        expected={(ep,layer,r) for ep,layer,r,w in rows
                  if ep in complete and w=='1' and r in (1,2)}
        info['router']=audit((folder/'hx52.trace').read_text(),table,expected)
    else:
        host.evidence(0,native,base.with_suffix('.hx47log').read_text())
    return host.identity(resp),info


GUARDED=dict(host.COMMON, HEXORA_OPENCL='1',HEXORA_HX45='serial62',
             HEXORA_HX47_BENCH='htp', HEXORA_HX47_STAGES='0')


def compare(ref, identity):
    if ref != identity:
        diff=next((i for i,(a,b) in enumerate(zip(ref[2],identity[2])) if a!=b),None)
        raise ValueError(f'BLOCKED: reference divergence, first token index={diff}')


def campaign(args):
    table=policy()
    root=args.out
    if args.cmd=='device':
        need(host.VERIFIER.is_file(),'build tools/blood_oracle first')
        root.mkdir(parents=True,exist_ok=False)
    for pi in args.prompts:
        reference=None
        for tag,policy_text in [('htp1',None),('htp2',None),('guard','0'*169),('live',table)]:
            dest=root/f'p{pi}-{tag}'
            if args.cmd=='device':
                thermal,mem=host.sensors(args)
                need(0<=thermal<3 and mem>=786432,'thermal or memory guard')
                env=GUARDED if policy_text is not None else host.ENV[0]
                hx.cmd_capture(SimpleNamespace(adb=args.adb,serial=args.serial,token_file=args.token_file,
                    case='C0',profile='c0',n_predict=32,persistent=False,prompts=str(pi),
                    out=dest,env=[f'{k}={v}' for k,v in env.items()],hx52_table=policy_text))
            identity,info=verify(dest,pi,policy_text)
            if reference is None:
                reference=identity
            compare(reference,identity)
            if tag=='live':
                need(all(info['router']['attempted'].get(k,0) for k in (1,2)),
                     'inconclusive: no CPU or GPU probe')
            print(json.dumps(dict(prompt=pi,tag=tag,**info)),flush=True)


if __name__=='__main__':
    cli=argparse.ArgumentParser()
    sub=cli.add_subparsers(dest='cmd',required=True)
    for name in ('device','replay'):
        parser=sub.add_parser(name)
        parser.add_argument('--out',type=Path,required=True)
        parser.add_argument('--prompts',type=int,nargs='+',choices=range(10),default=[4])
        if name=='device':
            parser.add_argument('--adb',default='adb')
            parser.add_argument('--serial',required=True)
            parser.add_argument('--token-file',required=True)
    args=cli.parse_args()
    need(args.prompts[0]==4 and len(set(args.prompts))==len(args.prompts),'P4 must run first')
    campaign(args)
