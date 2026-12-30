"""Simulated logs only. No device, process restart, or Android property changes."""
import contextlib,io,json,tempfile
from pathlib import Path
from unittest.mock import patch
import check_hx40_capture as hx
import qwen_pmin_sweep as sweep

with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()):
    f=Path(d)/'trace'
    rows=[f'I/log( 12) HX40 TOP epoch=1 layer={l} row=0 rows=1 limit=256 ids=0,1,2,3,4,5,6,7' for l in range(40)]
    def test(lines,pid=None):
        f.write_text('\n'.join(lines))
        return hx.inspect(f,'1',pid)
    assert test(rows,12)==0 and test(rows,13)==1
    assert test([rows[0].replace('12)','14)')]+rows[1:])==1
    assert test([rows[0].split(') ')[1]]+rows[1:],12)==1
    assert test(rows+['I/log( 12) HX40 READ_A epoch=1'])==1
    assert test(rows+['I/log( 12) HX40 INVALID epoch=1','I/log( 12) HX40 INVALID epoch=1 id=x'])==2
    data='draft acceptance = 0.99\n'
    with patch.object(sweep,'root_shell',return_value=data):
        assert sweep.parse_runtime_acceptance(len(data))['draft_acceptance']==[]
    with patch.object(sweep,'root_shell',return_value=data+'HXQ40 physical_slots=64 auto_p_min=0.2 effective_p_min=0.3'):
        assert sweep.parse_runtime_acceptance(len(data))['p_min_seen']==['0.3']
    with patch.object(sweep.sys,'argv',['test',str(Path(d)/'results'),'1','0.30']),patch.object(sweep,'adb',return_value=('false','')),patch.object(sweep,'set_prop') as prop:
        try:sweep.main()
        except RuntimeError:pass
        else:raise AssertionError()
        prop.assert_not_called()
        with patch.object(sweep,'adb',return_value=('true','')),patch.object(sweep,'root_shell',return_value='0.75'),patch.object(sweep,'restart_app',side_effect=TimeoutError):
            try:sweep.main()
            except TimeoutError:pass
            else:raise AssertionError()
            assert [x.args[0] for x in prop.call_args_list]==['0.30','0.75']
    # Mesure reelle CPH2747 a 0.65 : pont 17.83, moteur 18.12 (N au lieu de N-1), 64 jetons.
    real={'completion_tokens':64,'content_events':64,'ttft_ms':500,'total_ms':4034}
    log='prompt eval time = 1.0 ms ( 34.50 tokens per second)\n eval time = 3532 ms / 64 tokens ( 18.12 tokens per second)\n'
    with patch.object(sweep,'root_shell',return_value=log):
        got=sweep.token_rates(real,sweep.parse_runtime_acceptance(0))
    assert got=={'content_events':64,'token_tps':17.83,'server_tps':18.12}
    assert sweep.token_rates({'ok':False},{'eval_tps_timing':[1.0,2.0]})=={'content_events':None,'token_tps':None,'server_tps':None}
    # Passage complet simule : "natif" retire la surcharge, et le seuil est lu dans le journal du demarrage,
    # que le moteur recree a chaque lancement (il peut etre plus court que le precedent).
    logs=['ancien journal bien plus long '*9+' p_min=0.90 ','- n_max=6, n_min=0, p_min=0.30\np_min_base=0.99']
    state={'log':logs[0]}
    def shell(cmd,timeout=30):
        return state['log'] if cmd.startswith('cat ') and 'runtime.log' in cmd else ''
    out=Path(d)/'run.json'
    answer={'ok':True,'decode_tps':10.0,'text':'x'}
    for asked,confirmed in (('natif',None),('0.30',True),('0.65',False)):
        out.unlink(missing_ok=True);state['log']=logs[0]
        with patch.object(sweep.sys,'argv',['test',str(out),'1',asked]),patch.object(sweep,'adb',return_value=('true','')),\
             patch.object(sweep,'root_shell',side_effect=shell),patch.object(sweep,'set_prop') as prop,\
             patch.object(sweep,'restart_app',side_effect=lambda:state.update(log=logs[1])),\
             patch.object(sweep,'wait_ready',return_value=(True,'prêt')),patch.object(sweep,'complete',return_value=answer),\
             patch.object(sweep.time,'sleep'):
            sweep.main()
        rec=json.loads(out.read_text(encoding='utf-8'))[0]
        assert rec['p_min_seen']==['0.30'] and rec['p_min_confirmed'] is confirmed
        assert prop.call_args_list[0].args[0]==(None if asked=='natif' else asked)
print('PASS HX40 PID, locked device, failure restoration and log boundaries')
