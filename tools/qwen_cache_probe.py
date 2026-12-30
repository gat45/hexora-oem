"""One isolated pair per invocation. Use only against an idle test harness."""
import argparse, hashlib, json, os, re, time
from pathlib import Path
from urllib.request import Request, urlopen

PROMPTS = {'1': ('Explique en une phrase pourquoi le ciel est bleu.', 48),
           '2': ('Compte de 1 a 30 en francais, separes par des virgules.', 64)}


def bridge(route, payload=None):
    data = None if payload is None else json.dumps(payload).encode()
    req = Request('http://127.0.0.1:8790/qwen/'+route, data,
                  {'Content-Type':'application/json','X-Hexora-Token':os.environ['HEXORA_BRIDGE_TOKEN'].strip()})
    with urlopen(req, timeout=240 if route=='complete' else 45) as response:
        return response.read().decode()


def pid(status):
    match = re.search(r'^worker_pid=(\d+)$',status,re.M)
    if not match:
        raise ValueError('missing worker_pid')
    return int(match[1])


def pair(report, call=bridge, sleep=time.sleep):
    report['phase']='status'
    old=pid(call('status'))
    report['old_pid']=old
    report['phase']='stop'
    stopped=call('stop',{'wait_ms':30000})
    if not stopped.startswith('arrêt terminé : OK'):
        raise ValueError('stop incomplete')
    report['phase']='start'
    ack=call('start',{})
    if not ack.startswith('démarrage demandé'):
        raise ValueError('start refused')
    report['phase']='warmup'
    deadline=time.monotonic()+120
    while time.monotonic()<deadline:
        status=call('status')
        if status.startswith('prêt'):
            break
        if status.startswith(('échec','empoisonne','erreur','défaillant')):
            report['failure']=next((x for x in ('SocketTimeoutException','llama_decode=-3','empoisonne')
                                    if x in status),'not ready')
            raise ValueError('warmup failed')
        sleep(1)
    else:
        raise TimeoutError('ready timeout')
    worker=pid(status)
    if worker==old:
        raise ValueError('stale worker')
    report['pid']=worker
    sleep(1)
    for position,key in enumerate(report['order'],1):
        report['phase']=f'P{key}@{position}'
        prompt,limit=PROMPTS[key]
        payload=dict(prompt=prompt,max_tokens=limit,temperature=0.6,seed=report['seed'])
        if report['cache']!='default':
            payload['cache_prompt']=report['cache']=='on'
        r=json.loads(call('complete',payload))
        if not r.get('ok'):
            report['http']=r.get('http')
            report['failure']='decode -3' if 'llama_decode=-3' in str(r.get('error')) else 'generation'
            raise ValueError('generation failed')
        if r.get('natif',{}).get('worker_pid')!=worker:
            raise ValueError('worker changed')
        if r.get('cache_prompt_requested')!=payload.get('cache_prompt'):
            raise ValueError('bridge did not forward requested mode')
        t=r.get('server_timings') or {}
        cached=r.get('cached_prompt_tokens')
        if cached is None:
            cached=t.get('cache_n')
        row={k:r.get(k) for k in ('prompt_tokens','completion_tokens','ttft_ms','decode_ms',
                                   'total_ms','content_events','finish_reason')}
        row.update(position=position,prompt='P'+key,cached_tokens=cached,
                   sse_events_s=r.get('decode_tps'),
                   text_sha256=hashlib.sha256(r['text'].encode()).hexdigest(),
                   timings={k:t.get(k) for k in ('prompt_n','prompt_ms','predicted_n','predicted_ms',
                                                'predicted_per_second','draft_n','draft_n_accepted')})
        report['rows'].append(row)
        if report['cache']=='off' and cached!=0:
            raise ValueError('cache bypass not proven')
    report['phase']='done'


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('out',type=Path)
    parser.add_argument('order',choices=('11','12','21','22'))
    parser.add_argument('cache',choices=('default','on','off'))
    parser.add_argument('--seed',type=int,default=42)
    args=parser.parse_args()
    rec=dict(order=args.order,cache=args.cache,seed=args.seed,rows=[])
    with args.out.open('x',encoding='utf-8') as f:
        try:
            pair(rec)
        except Exception as exc:
            rec['error_type']=type(exc).__name__
            raise
        finally:
            json.dump(rec,f,indent=2,ensure_ascii=False)
