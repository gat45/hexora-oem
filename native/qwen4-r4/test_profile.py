"""Simulate six arms of the runner without device or model files."""
from pathlib import Path
import tempfile,sys,runpy,os,contextlib,io
from unittest.mock import patch
import q4
import numpy as np
from test_routes import fixture
with tempfile.TemporaryDirectory() as td:
    root=Path(td)
    (root/'experts-htp-tiled').mkdir()
    (root/'experts-htp-tiled/manifest.json').write_text('{}')
    (root/'tokens').write_text('1 1')
    (root/'probe').touch()
    q4.export(root/'r4',np.ones((2048,4)),np.ones((4,128)),4,'a'*64)
    fault=None
    def fake(cmd,stdout,env,**kw):
        assert cmd[-1]=='--no-split-v1' and 'HEXORA_TRACE_TOP8' not in env
        arm=cmd[-2]
        arm.mkdir()
        w=int(cmd[6])
        for i in range(0,2,w):
            timing=None
            for line in fixture(w,env['HEXORA_HX45']):
                if line.startswith('HX4 '):
                    timing=line.replace('HX4 0 ',f'HX4 {i} ')
                    continue
                if 'eligible' in line and arm.name!='candidate':continue
                print(line.replace(' 1 ',f' {i+1} ',1),file=stdout)
            if env.get('HEXORA_HTP_WEIGHTS')=='1':
                for l in range(40):
                    for row in range(w):
                        inject=arm.name=='candidate' and l==39 and row==0
                        if inject and fault=='missing':continue
                        word='3e000001' if inject and fault=='drift' else '3e000000'
                        print(f'HXNS_HTP_W {i+1} {l} {l} {row}',*[word]*8,file=stdout)
            print(timing,file=stdout)
        z=np.zeros(128,'f');z[1]=1+(.001 if arm.name=='candidate' else 0)
        for j in (0,1):z.tofile(arm/f'{j}.z')
    info=dict(v=128,bundle='a'*64,stride=1769472)
    src=Path(q4.__file__).resolve().parents[2]
    import subprocess
    for mode in ('control','shadow','serial62','mix62'):
        args=['profile',src,root/'probe',root,root/'r4',root/'tokens',root/mode,'32',mode]
        with patch.object(sys,'argv',list(map(str,args))),patch.object(q4,'identity',return_value=info),patch.object(subprocess,'run',fake),contextlib.redirect_stdout(io.StringIO()):
            runpy.run_path(str(Path(__file__).with_name('profile.py')),run_name='__main__')
        assert (root/mode/'profile-r4.json').is_file()
        for fault in (None,'missing','drift'):
            dest=root/(mode+str(fault))
            args[6]=dest
            with patch.object(sys,'argv',list(map(str,args))+['--htp-weights']),patch.object(q4,'identity',return_value=info),patch.object(subprocess,'run',fake),contextlib.redirect_stdout(io.StringIO()):
                try:runpy.run_path(str(Path(__file__).with_name('profile.py')),run_name='__main__')
                except ValueError as ex:
                    assert fault and ('HTP coverage' if fault=='missing' else 'HTP weights differ') in str(ex)
                    assert not (dest/'profile-r4.json').exists()
                else:
                    assert not fault
                    import json
                    results=json.loads((dest/'profile-r4.json').read_text())
                    assert len(results)==2 and all(r['htp_weights_verified'] for r in results)
                    assert not list(dest.rglob('*.z'))
print('PASS strict HTP synthetic profiler, missing layer and one-bit weight drift rejected')
print('PASS simulated profiler 4 modes x 2 widths x 3 arms')
