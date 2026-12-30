"""One P1/P2 pair on a fresh ready harness. No device configuration changes."""
import argparse
import json
import os
from pathlib import Path
import re
import time
import urllib.request

PROMPTS = [('P1','Explique en une phrase pourquoi le ciel est bleu.',48),
           ('P2','Compte de 1 a 30 en francais, separes par des virgules.',64)]


def collect(folder):
    token=os.environ['HEXORA_BRIDGE_TOKEN'].strip()
    if not token:
        raise ValueError('empty bridge token')
    folder.mkdir(exist_ok=False)
    time.sleep(1)
    for name,prompt,limit in PROMPTS:
        data=json.dumps(dict(prompt=prompt,max_tokens=limit,temperature=0.6)).encode()
        req=urllib.request.Request('http://127.0.0.1:8790/qwen/complete',data,
            {'Content-Type':'application/json','X-Hexora-Token':token})
        start=time.monotonic_ns()
        with urllib.request.urlopen(req,timeout=240) as response:
            result=json.load(response)
        wall=(time.monotonic_ns()-start)//1000
        record={k:result.get(k) for k in ('ok','completion_tokens','ttft_ms','total_ms',
                                          'content_events','decode_tps','decode_tps_methode')}
        record.update(prompt=name,limit=limit,wall_us=wall)
        with (folder/(name+'.json')).open('x') as out:
            json.dump(record,out)
        if result.get('ok') is not True:
            raise RuntimeError(name+' failed')


def analyze(folder,log):
    # Supply only the two requests of a single PID, excluding READY and warmup.
    lines=[line for line in log.splitlines() if 'HXDF clock' in line]
    if len(lines)!=2 or any(x in log for x in ('HX40 READ_A','HXNS_HTP_ERROR','HXDF plan','HXNS_GPU ')):
        raise ValueError('require exactly two uninstrumented clock receipts')
    results={}
    last=None
    for (name,_,limit),line in zip(PROMPTS,lines):
        m=re.search(r'HXDF clock task=(\d+) tokens=(\d+) batches=(\d+) us=(\d+)(?:\s|$)',line)
        if not m:
            raise ValueError('bad clock')
        task,n,batches,us=map(int,m.groups())
        r=json.loads((folder/(name+'.json')).read_text())
        if not (r['ok'] is True and r['prompt']==name and r['limit']==limit and
                2<=batches<=n<=limit and n==r['completion_tokens'] and
                0<us<=r['wall_us'] and (last is None or task>last)):
            raise ValueError(name+' inconsistent native/bridge receipt')
        last=task
        results[name]=dict(task=task,tokens=n,batches=batches,native_tok_s=(n-1)*1e6/us,
                           sse_events_s=r['decode_tps'],wall_tok_s=n*1e6/r['wall_us'])
    return results


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('folder',type=Path)
    parser.add_argument('--log',type=Path,help='analyze existing files without sending requests')
    args=parser.parse_args()
    if args.log:
        print(json.dumps(analyze(args.folder,args.log.read_text(encoding='utf-8',errors='replace')),indent=2))
    else:
        collect(args.folder)
