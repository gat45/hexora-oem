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
PIPELINE_ARMS=('mobiinfer','mix62_off','mix62_on')

def check_pipeline(folder,r):
    from htp_weights import capture
    from routes import routes
    from overlap import summarize
    on=r['arm']=='mix62_on'
    require(type(r['pipeline']) is int and r['pipeline']==int(on),'pipeline flag')
    n=r['tokens']
    require(type(r['slots']) is int,'slot capacity')
    ids=np.load(folder/'ids.npy',allow_pickle=False)
    weights=np.load(folder/'weights.npy',allow_pickle=False)
    for width in (1,2):
        lines=(folder/f'base{width}.log').read_text(errors='replace').splitlines()
        selected,_=routes(lines,width,n,'mix62',slots_capacity=r['slots'])
        require(np.array_equal(ids.reshape(-1,8),selected),'HXNS vs saved IDs')
        require(weights.astype('>f4').tobytes()==b''.join(capture(lines,width,n)),
                'HTP vs saved weights')
        stats=summarize(lines)
        require(stats['rows']==n and stats['epochs']==(n+width-1)//width,'kick coverage')
        require((stats['early']>0)==on,'pipeline not observed')
        maps=[int(m[1]) for line in lines if (m:=re.search(r'\bHXNS (\d+) 0 0 ',line))]
        kicks=[int(m[1]) for line in lines if (m:=re.search(r'\bHX47 kick epoch=(\d+) ',line))]
        require(maps==kicks,'kick epoch mismatch')
        for line in lines:
            if 'HX47 kick ' in line:
                m=re.search(r'map_begin_us=(\d+) map_end_us=(\d+)',line)
                require(m and all((int(t)>0)==on for t in m.groups()),'wrong map path')

def report(root,pipeline=False):
    runs=json.loads((root/'runs.json').read_text())
    arms=PIPELINE_ARMS if pipeline else ARMS
    cycle=arms+arms[::-1]
    require(len(runs)>=len(cycle) and len(runs)%len(cycle)==0,'incomplete cycle')
    ref={};stats={k:[] for k in arms}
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
        if pipeline and arm!='mobiinfer':
            require(r['slots']==runs[1]['slots'],'mixed slot capacity')
            require(re.fullmatch('[a-f0-9]{64}',r['skel_sha256']) and
                    r['skel_sha256']==runs[1]['skel_sha256'],'mixed DSP skeletons')
            check_pipeline(root/str(i),r)
        stats[arm].append(((n-1)*1e6/r['decode_us'],r['ttft_us']/1000,r['rss_kib']))
    base=median(x[0] for x in stats['mobiinfer'])
    result={}
    for arm,s in stats.items():
        speed=median(x[0] for x in s)
        result[arm]=dict(tok_s=speed,delta_tok_s=speed-base,delta_pct=100*(speed/base-1),
                         ttft_ms=median(x[1] for x in s),peak_rss_kib=max(x[2] for x in s),runs=len(s))
    if pipeline:
        off=result['mix62_off']['tok_s']
        on=result['mix62_on']['tok_s']
        result['mix62_on'].update(vs_off_tok_s=on-off,vs_off_pct=100*(on/off-1))
    return result
if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('root',type=Path)
    parser.add_argument('--pipeline',action='store_true')
    args=parser.parse_args()
    print(json.dumps(report(args.root,args.pipeline),indent=2,allow_nan=False))
