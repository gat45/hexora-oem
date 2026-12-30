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
