"""Separate Q4_0 probe, no HTP eval callback. Never launches the legacy probe ABI."""
from pathlib import Path
import hashlib,sys,subprocess,json,os
from routes import routes,compare,require

def main():
    strict=sys.argv[-1]=='--htp-weights'
    args=sys.argv[1:-1] if strict else sys.argv[1:]
    if len(args)!=8:sys.exit('profile.py HEXORA_ROOT PROBE_NS PACK R4 TOKENS NEW_OUT SLOTS control|shadow|serial62|mix62 [--htp-weights]')
    root,probe,pack,adapter,tokens,out,slots,mode=args
    require(mode in ('control','shadow','serial62','mix62'),'select one backend')
    os.umask(0o077)
    src=Path(root)/'runtime/qwen4_lora'
    require(hashlib.sha256((src/'q4.py').read_bytes()).hexdigest()=='e908cbdda1b356393304253235fb38dc2014f207e8c089490daafbe6adcf2aee','unexpected q4.py')
    sys.path.insert(0,str(src))
    from q4 import digest,identity,header,np,gate,logp
    pack,probe,out=map(Path,(pack,probe,out))
    out.mkdir(mode=0o700)
    info=identity(pack)
    require(info['stride']==1769472,'Q4_0 only')
    v=info['v']
    model=pack/'models/qwen4-les-hexagon.gguf'
    experts=pack/'experts-htp-tiled'
    if not experts.exists():experts=model.parent/experts.name
    manifest=experts/'manifest.json'
    ids=list(map(int,Path(tokens).read_text().split()))
    require(2<=len(ids)<=4096 and min(ids)>=0 and max(ids)<v,'ids')
    pinned=out/'tokens'
    pinned.write_text(' '.join(map(str,ids)))
    candidate=out/'candidate.gguf'
    require(Path(adapter).stat().st_size<=32*1024*1024,'adapter')
    candidate.write_bytes(Path(adapter).read_bytes())
    m,t,_=header(candidate)
    require(m['hexora.bundle_sha256']==info['bundle'] and m['adapter.lora.alpha']==4,'identity')
    require(t['output.weight.lora_a'][0]==(2048,4) and t['output.weight.lora_b'][0]==(4,v),'R4')
    info.update(adapter=digest(candidate),manifest=digest(manifest),tokens=digest(pinned),probe=digest(probe),mode=mode)
    (out/'identity.json').write_text(json.dumps(info))
    env=dict(os.environ,LLAMA_MOE_HTP_PACKED_DIR=str(experts.resolve()),HEXORA_OPENCL='1',
             HEXORA_HX45=mode,HEXORA_SLOT_ORACLE='1')
    for k in ('HEXORA_TRACE_TOP8','HEXORA_HX45_SKIP_WRITE','HEXORA_HX45_NO_EXEC','HEXORA_R4_PATH','HEXORA_R4_ACK','HEXORA_R4_CONTEXT'):
        env.pop(k,None)
    env.pop('HEXORA_HTP_WEIGHTS',None)
    if strict:
        from htp_weights import capture
        env['HEXORA_HTP_WEIGHTS']='1'
    summary=[]
    reference=None
    for width in (1,2):
        folder=out/str(width)
        folder.mkdir()
        perf={}
        for arm in ('base','candidate','restore'):
            cmd=[probe.resolve(),model,manifest,info['bundle'],candidate if arm=='candidate' else '-',
                 pinned,str(width),slots,folder/arm,'--no-split-v1']
            logfile=folder/(arm+'.log')
            with logfile.open('x') as log:
                subprocess.run(cmd,stdout=log,stderr=subprocess.STDOUT,check=True,env=env,timeout=3600)
            lines=logfile.read_text(errors='replace').splitlines()
            rows,perf[arm]=routes(lines,width,len(ids),mode,
                                  arm=='candidate',slots_capacity=int(slots))
            if strict:
                weights=capture(lines,width,len(ids))
                if reference is None:reference=(rows,weights)
                compare(reference[0],rows)
                for k,(a,b) in enumerate(zip(reference[1],weights)):
                    require(a==b,f'HTP weights differ {arm} rows={width} token={k//40} layer={k%40}')
                perf[arm].update(htp_weight_vectors=len(weights),htp_weight_sha256=hashlib.sha256(b''.join(weights)).hexdigest())
            if arm=='base':gold=rows
            else:compare(gold,rows)
        effect=0.0
        for j in range(len(ids)):
            z,c,r=[np.fromfile(folder/k/f'{j}.z',dtype='<f4').astype(float)[None,:] for k in ('base','candidate','restore')]
            require(all(x.size==v and np.isfinite(x).all() for x in (z,c,r)),'logits')
            require(np.array_equal(z,r),f'restore {j}')
            lp=logp(z)
            # Un décalage uniforme des logits ne constitue pas un effet mesurable.
            effect=max(effect,float(np.max(np.abs(logp(c)-lp))))
            require(z.argmax()==c.argmax(),f'top1 {j}')
            require((np.exp(lp)*(lp-logp(c))).sum()<=1e-4,f'KL {j}')
            if j+1<len(ids):require(gate(z,c,np.array([ids[j+1]])),f'protected {j}')
        require(effect>1e-7,'no measurable effect')
        speed=lambda k:perf[k]['instrumented_tok_s']
        summary.append(dict(width=width,mode=mode,layers=40,htp_weights_verified=strict,measurements=perf,
            effect_max_logp_delta=effect,
            candidate_pct=100*(speed('candidate')/speed('base')-1),
            restore_drift_pct=100*(speed('restore')/speed('base')-1)))
    # Comparaison directe rows=1 contre rows=2 pour chaque bras et chaque token.
    for j in range(len(ids)):
        for arm in ('base','candidate','restore'):
            a=np.fromfile(out/'1'/arm/f'{j}.z',dtype='<f4').astype(float)[None,:]
            b=np.fromfile(out/'2'/arm/f'{j}.z',dtype='<f4').astype(float)[None,:]
            require(a.size==v and b.size==v and np.isfinite(a).all() and np.isfinite(b).all(),'rows logits')
            require(a.argmax()==b.argmax(),f'rows top1 {arm} {j}')
            la,lb=logp(a),logp(b)
            require((np.exp(la)*(la-lb)).sum()<=1e-4 and (np.exp(lb)*(lb-la)).sum()<=1e-4,
                    f'rows divergence {arm} {j}')
    # Les traces de logits complètes ne sont conservées qu'en cas de divergence.
    for width in (1,2):
        for arm in ('base','candidate','restore'):
            for j in range(len(ids)):
                (out/str(width)/arm/f'{j}.z').unlink()
    with (out/'profile-r4.json').open('x') as f:json.dump(summary,f,indent=2)
    print(json.dumps(summary,indent=2))
if __name__=='__main__':main()

