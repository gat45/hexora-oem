from compare_mobi import ARMS,report,Path,json,np
import tempfile
with tempfile.TemporaryDirectory() as d:
    p=Path(d)
    runs=[]
    for i,arm in enumerate(ARMS+ARMS[::-1]):
        runs.append(dict(arm=arm,device='CPH2747',arch='qwen4exp',quant='Q4_0',ctx=16384,lora=False,
                         bundle='a'*64,prompt_sha256='b'*64,policy_sha256='c'*64,process=str(i),
                         decode_us=50000 if arm=='mix62' else 100000,ttft_us=10000,rss_kib=100,
                         tokens=2,vocab=128,intervals=1,thermal_status=0,start_c=30,throttled=False,
                         timer='native_decode',engine_sha256=('d' if arm=='mobiinfer' else 'e')*64,oracle_backend='htp_no_split',instrumented_timing=False))
        q=p/str(i);q.mkdir()
        np.save(q/'tokens',np.arange(2,dtype='<i4'))
        np.save(q/'ids',np.tile(np.arange(8,dtype='<i4'),(2,40,1)))
        np.save(q/'weights',np.full((2,40,8),.125,dtype='<f4'))
        np.save(q/'logits',np.tile(np.arange(128,dtype='<f4'),(2,1)))
    def run():
        (p/'runs.json').write_text(json.dumps(runs))
        return report(p)
    def reject():
        try:run()
        except ValueError:return
        raise AssertionError('false pass')
    assert run()['mix62']['delta_pct']==100
    for k,bad in [('engine_sha256','e'*64),('timer','sse'),('start_c',32),('intervals',2),('arm','mix62'),('oracle_backend','cpu_reference')]:
        old=runs[-1][k];runs[-1][k]=bad;reject();runs[-1][k]=old
    for k in ('ids','weights','logits','tokens'):
        f=q/(k+'.npy')
        x=np.load(f);y=x.copy();y.flat[-1]+=1;np.save(f,y);reject();np.save(f,x)
print('PASS synthetic four OEM modes plus independent MobiInfer, thermal, order, oracle and timing gates')

from compare_mobi import PIPELINE_ARMS
def trace(width,on):
    log=[]
    for i in range(0,4,width):
        e=i//width+1
        early=int(on and i>0)
        left,right=((4,6) if early else (1,2)) if on else (0,0)
        log.append(f'HX47 kick epoch={e} early={early} begin_us=1 post_us=3 map_begin_us={left} map_end_us={right} htp_window_start_us=8')
        for layer in range(40):
            for row in range(width):
                slots='0,1,2,3,4,5,-1,-1' if layer==0 else '0,1,2,3,4,5,6,7'
                log.append(f'HXNS {e} {layer} {row} {width} {6 if layer==0 else 8} 0,1,2,3,4,5,6,7 {slots}')
                log.append(f'HXNS_HTP_W {e} {layer} {layer} {row}'+' 3e000000'*8)
        for row in range(width):
            t=4+row*6
            log.append(f'HXNS_GPU {e} {row} 6 7 11 12 2 32')
            log.append(f'HX47 joined epoch={e} rows={width} row={row} worker_us={t} submit_us={t+1} complete_us={t+5} htp_window_end_us=13 wait_us=3')
        log.append(f'HX4 {i} {width} 1000 500')
    return '\n'.join(log)

with tempfile.TemporaryDirectory() as d:
    p=Path(d)
    runs=[]
    for i,arm in enumerate(PIPELINE_ARMS+PIPELINE_ARMS[::-1]):
        on=arm=='mix62_on'
        runs.append(dict(device='CPH2747',arch='qwen4exp',quant='Q4_0',ctx=16384,lora=False,
            bundle='a'*64,prompt_sha256='b'*64,policy_sha256='c'*64,process=str(i),arm=arm,
            decode_us=150000 if on else 300000,ttft_us=10000,rss_kib=100,
            tokens=4,vocab=128,intervals=3,thermal_status=0,start_c=30,throttled=False,
            timer='native_decode',engine_sha256=('d' if arm=='mobiinfer' else 'e')*64,
            oracle_backend='htp_no_split',instrumented_timing=False,pipeline=int(on),
            slots=108,skel_sha256='f'*64))
        q=p/str(i);q.mkdir()
        np.save(q/'tokens',np.arange(4,dtype='<i4'))
        np.save(q/'ids',np.tile(np.arange(8,dtype='<i4'),(4,40,1)))
        np.save(q/'weights',np.full((4,40,8),.125,dtype='<f4'))
        np.save(q/'logits',np.tile(np.arange(128,dtype='<f4'),(4,1)))
        if arm!='mobiinfer':
            for width in (1,2):
                (q/f'base{width}.log').write_text(trace(width,on))
    def run_pipeline():
        (p/'runs.json').write_text(json.dumps(runs))
        return report(p,pipeline=True)
    def must_fail():
        try:run_pipeline()
        except ValueError:return
        raise AssertionError('pipeline false pass')
    result=run_pipeline()['mix62_on']
    assert result['vs_off_pct']==result['delta_pct']==100 and result['vs_off_tok_s']==10
    for key,bad in [('pipeline',0),('slots',64),('skel_sha256','1'*64)]:
        old=runs[2][key];runs[2][key]=bad;must_fail();runs[2][key]=old
    f=p/'2'/'base2.log'
    gold=f.read_text()
    for bad in (trace(2,False),gold.replace('early=1','early=0'),
                gold.replace('3e000000','3e000001',1),gold.replace('HXNS 1 39','missing',1)):
        f.write_text(bad);must_fail()
print('PASS synthetic MobiInfer/mix62 OFF/ON, 40 layers x both widths, flags, DSP, oracle drift')
