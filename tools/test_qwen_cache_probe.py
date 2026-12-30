from qwen_cache_probe import pair, json, PROMPTS
from http.client import RemoteDisconnected

def exercise(order,mode,fault=''):
    requests=[]
    def mock(route,payload=None):
        if route=='status':
            if not requests:
                requests.append('status')
                return 'prêt\nworker_pid=1'
            if fault=='timeout':return 'échec génération de contrôle: SocketTimeoutException'
            if fault=='decode':return 'échec génération de contrôle: HTTP 500 llama_decode=-3'
            return 'prêt\nworker_pid='+('1' if fault=='same' else '2')
        if route=='stop':return 'arrêt terminé : OK'
        if route=='start':return 'démarrage demandé'
        if fault=='disconnect':raise RemoteDisconnected()
        requests.append(payload)
        return json.dumps(dict(ok=True,text='synthetic',natif=dict(worker_pid=3 if fault=='changed' else 2),
                               cache_prompt_requested=payload.get('cache_prompt'),
                               cached_prompt_tokens=1 if fault=='cache' else 0))
    report=dict(order=order,cache=mode,seed=42,rows=[])
    try: pair(report,mock,lambda t:None)
    except (ValueError,RemoteDisconnected):
        assert fault and report['phase']!='done'
        if fault=='timeout':assert report['failure']=='SocketTimeoutException'
        if fault=='decode':assert report['failure']=='llama_decode=-3'
        return
    assert not fault and report['phase']=='done'
    assert [r['prompt'] for r in requests[1:]]==[PROMPTS[k][0] for k in order]
    assert all(('cache_prompt' in r)==(mode!='default') for r in requests[1:])

for o in ('11','12','21','22'):
    for m in ('on','off','default'):exercise(o,m)
for f in ('same','changed','timeout','decode','disconnect','cache'):exercise('11','off',f)
print('PASS 12 synthetic order/cache pairs + 6 failure cases')
