"""Invoke the pinned Hexora instrumented profiler, no activation or edits to installed assets."""
from pathlib import Path
import hashlib,sys,subprocess,json,os

def report(lines):
    arms={}
    for line in lines:
        if not line.startswith('{'):continue
        row=json.loads(line)
        key=(row['width'],row['arm'])
        assert_key=key not in arms and row['layers']==40 and 0<row['instrumented_tok_s']<float('inf')
        if not assert_key: raise ValueError('incomplete or duplicate measurement')
        arms[key]=row
    if len(arms)!=6 or not lines or lines[-1]!='PASS protected prefix only; no promotion':
        raise ValueError('oracle not complete')
    result=[]
    for width in [1,2]:
        base,cand,restore=[arms[width,k]['instrumented_tok_s'] for k in ('base','candidate','restore')]
        result.append(dict(width=width,base=base,candidate=cand,restore=restore,
                           candidate_pct=100*(cand/base-1),restore_drift_pct=100*(restore/base-1),
                           peak_rss_kib=arms[width,'candidate']['rss_peak_kib']))
    return result

def main():
    if len(sys.argv)!=8:sys.exit('profile.py HEXORA_ROOT PROBE PACK R4 TOKENS NEW_OUT SLOTS')
    root,probe,pack,adapter,tokens,out,slots=sys.argv[1:]
    os.umask(0o077)
    src=Path(root)/'runtime/qwen4_lora'
    hashes={'campaign.py':'ea30260d6b482950e727af2e9a6d74e78b1ad41d82a5732714827ed220545899',
            'q4.py':'e908cbdda1b356393304253235fb38dc2014f207e8c089490daafbe6adcf2aee',
            'probe.cpp':'11fb787edbc6d6db5958f1547b3c3c65b96d6aa978c7a82b75cc83008708222c'}
    for name,h in hashes.items():
        if hashlib.sha256((src/name).read_bytes()).hexdigest()!=h:raise ValueError(name)
    cmd=[sys.executable,'-B',src/'campaign.py',probe,pack,adapter,tokens,out,'--slots',slots]
    run=subprocess.run(cmd,stdout=subprocess.PIPE,text=True,check=True)
    data=report(run.stdout.splitlines())
    with (Path(out)/'profile-r4.json').open('x') as f:json.dump(data,f,indent=2)
    print(json.dumps(data,indent=2))
if __name__=='__main__':main()
