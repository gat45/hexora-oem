"""Simulated logs only. No device, process restart, or Android property changes."""
import contextlib,io,tempfile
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
print('PASS HX40 PID, locked device, failure restoration and log boundaries')
