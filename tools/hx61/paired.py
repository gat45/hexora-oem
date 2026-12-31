"""Read-only comparison of four separate HX61/HX62 trials plus greedy control."""
import argparse
import json
import math
from pathlib import Path
import re
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from cache_oracle import require, validate_tokens, audit

ARMS=('greedy','base','bounded','stage1','stage2')

def settings(arm):
    env=dict(HEXORA_HX61_PLE='bounded' if arm=='bounded' else 'off',
             HEXORA_DRAFT_P_MIN='0.65',HEXORA_HX61_FIXED='1',
             HEXORA_NO_PROPOSALS=str(int(arm=='greedy')))
    if arm.startswith('stage'):
        env['HEXORA_HX62_DRAFT']=f'/data/user/0/com.hexora.harness/files/hx62-{arm}.gguf'
    return env

def verify_log(arm,log):
    require(log.count('HX61 fixed adaptive=0 io=0')==1,'adaptive mode')
    require(('HX61 bounded rows=' in log)==(arm=='bounded'),'PLE mode mismatch')
    paths=re.findall(r'MoE runtime: draft = (.+?) \(n_max=\d+ p_min=([\d.]+)',log)
    require(len(paths)==1 and float(paths[0][1])==.65,'missing or ambiguous draft')
    path=paths[0][0]
    if arm.startswith('stage'):
        require(path==settings(arm)['HEXORA_HX62_DRAFT'] and
                f'HX62 requested hx62-{arm}.gguf' in log,'wrong Universal draft')
    else:
        require('hx62-' not in path and 'HX62 requested' not in log,'unexpected draft')
    return path

def check_tokens(ref,r):
    require(ref['model']==r['model'] and ref['prompt']==r['prompt'],'different target or prompt')
    require(len(ref['tokens'])==len(r['tokens']),'length mismatch')
    for i,(a,b) in enumerate(zip(ref['tokens'],r['tokens'])):
        require(a==b,f'first token mismatch at {i}: {a} vs {b}')

def read(root,arm,pi,profile):
    folder=root/arm
    base=folder/f'p{pi}'
    raw=json.loads(base.with_suffix('.json').read_bytes())
    v=validate_tokens(raw,32,no_proposals=arm=='greedy')
    v['prompt']=raw['prompt']
    require(math.isfinite(v['validated_tps']) and v['validated_tps']>0,'bad speed')
    env=(folder/'debug_env_actual.txt').read_text().splitlines()
    for key,value in settings(arm).items():
        require([x for x in env if x.startswith(key+'=')]==[key+'='+value],key)
    log=(folder/'qwen.log').read_text()
    v['draft']=verify_log(arm,log)
    if profile:
        report=audit(*(base.with_suffix(ext).read_text() for ext in ('.txt','.hx47log','.pagerlog')))
        require(len(report['layers'])==40,'incomplete oracle')
        v['profile']={key:sum(layer[key] for layer in report['layers'])
                      for key in ('miss','bytes','pread_ns','wall_ns')}
    else:
        require(not any(x.split('=',1)[0] in ('HEXORA_HX47_TOP8','HEXORA_HX54_TRACE',
                'HEXORA_HX47_TRACE_FILE','HEXORA_ROUTE_TRACE') for x in env),'instrumented run')
    return v

def compare(root,pi):
    result={}
    for arm in ARMS:
        trial=read(root/'profile',arm,pi,True)
        if arm=='greedy':
            ref=trial
        check_tokens(ref,trial)
        if arm in ('bounded','base'):
            require(trial['draft']==ref['draft'],'baseline drift')
        result[arm]=dict(profile=trial['profile'],draft=trial['draft'])
    for arm in ARMS:
        clean=read(root/'speed',arm,pi,False)
        check_tokens(ref,clean)
        require(clean['draft']==result[arm]['draft'],'different speed draft')
        t=clean['timings']
        result[arm].update(validated_tps=clean['validated_tps'],accepted=t.get('draft_n_accepted',0),
                           proposed=t.get('draft_n',0),rollback_rows=t.get('draft_rollback_rows',0))
    for row in result.values():
        row['vs_base_pct']=100*(row['validated_tps']/result['base']['validated_tps']-1)
    return result

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('folder',nargs='?',type=Path)
    p.add_argument('--prompt',type=int,choices=range(10),default=4)
    a=p.parse_args()
    print(json.dumps(compare(a.folder,a.prompt) if a.folder else {k:settings(k) for k in ARMS},indent=2))
