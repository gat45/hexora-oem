"""python compare_mobi.py DIR
DIR/runs.json is an array ordered mobiinfer,control,shadow,serial62,mix62 then reverse.
Each run i has DIR/i/{tokens,ids,weights,logits}.npy from fixed-prefix replay.
decode_us measures N-1 native decode intervals, excludes instrumentation and TTFT.
"""
import json,re,sys
from pathlib import Path
from statistics import median
import numpy as np
from routes import require

ARMS=('mobiinfer','control','shadow','serial62','mix62')
def report(root):
    runs=json.loads((root/'runs.json').read_text())
    cycle=ARMS+ARMS[::-1]
    require(len(runs)>=len(cycle) and len(runs)%len(cycle)==0,'incomplete cycle')
    ref={};stats={k:[] for k in ARMS}
    temps=[];processes=set()
    for i,r in enumerate(runs):
        arm=r['arm']
        require(arm==cycle[i%len(cycle)],'order')
        require(r['device']=='CPH2747' and r['arch']=='qwen4exp' and r['quant']=='Q4_0'
                and r['ctx']==16384 and r['lora'] is False,'model configuration')
        for k in ('bundle','prompt_sha256','policy_sha256'):
            require(re.fullmatch('[a-f0-9]{64}',r[k]) and r[k]==runs[0][k],k)
        require(r['process'] and r['process'] not in processes,'fresh process')
        processes.add(r['process'])
        for k in ('decode_us','ttft_us','rss_kib','tokens','vocab'):
            require(type(r[k]) is int and r[k]>0,k)
        n,v=r['tokens'],r['vocab']
        require(r['timer']=='native_decode' and type(r['intervals']) is int,'native clock')
        require(re.fullmatch('[a-f0-9]{64}',r['engine_sha256']),'engine identity')
        require((r['engine_sha256']==runs[0]['engine_sha256'])==(arm=='mobiinfer'),'reference binary')
        if arm!='mobiinfer':require(r['engine_sha256']==runs[1]['engine_sha256'],'mixed OEM builds')
        require(2<=n<=4096 and 2<=v<=1000000 and r['intervals']==n-1,'decode')
        require(type(r['start_c']) in (int,float) and r['thermal_status']==0 and 0<r['start_c']<60 and r['throttled'] is False,'thermal')
        temps.append(r['start_c'])
        require(max(temps)-min(temps)<=1.0,'cold start temperature spread')
        require(r['oracle_backend']=='htp_no_split' and r['instrumented_timing'] is False,'separate native oracle')
        for k,shape,dtype in [('tokens',(n,),'<i4'),('ids',(n,40,8),'<i4'),
                              ('weights',(n,40,8),'<f4'),('logits',(n,v),'<f4')]:
            a=np.load(root/str(i)/(k+'.npy'),mmap_mode='r',allow_pickle=False)
            require(a.shape==shape and a.dtype==np.dtype(dtype),k+' shape/type')
            if k=='tokens':require(a.min()>=0 and a.max()<v,'token')
            if k=='ids':require(a.min()>=0 and a.max()<256 and (np.diff(np.sort(a),axis=-1)>0).all(),'top8')
            if k=='weights':require(a.min()>=0 and (a.max(axis=-1)>0).all(),'weights')
            if i==0:ref[k]=a
            require(ref[k].shape==shape,'different lengths')
            for j,row in enumerate(a):
                require(np.isfinite(row).all() and row.tobytes()==ref[k][j].tobytes(),f'{arm} {k} token {j}')
        stats[arm].append(((n-1)*1e6/r['decode_us'],r['ttft_us']/1000,r['rss_kib']))
    base=median(x[0] for x in stats['mobiinfer'])
    result={}
    for arm,s in stats.items():
        speed=median(x[0] for x in s)
        result[arm]=dict(tok_s=speed,delta_tok_s=speed-base,delta_pct=100*(speed/base-1),
                         ttft_ms=median(x[1] for x in s),peak_rss_kib=max(x[2] for x in s),runs=len(s))
    return result
if __name__=='__main__':print(json.dumps(report(Path(sys.argv[1])),indent=2,allow_nan=False))
