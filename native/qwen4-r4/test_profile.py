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
    def fake(cmd,stdout,env,**kw):
        assert cmd[-1]=='--no-split-v1' and 'HEXORA_TRACE_TOP8' not in env
        arm=cmd[-2]
        arm.mkdir()
        w=int(cmd[6])
        for i in range(0,2,w):
            for line in fixture(w,env['HEXORA_HX45']):
                if 'eligible' in line and arm.name!='candidate':continue
                print(line.replace('HX4 0 ',f'HX4 {i} ').replace(' 1 ',f' {i+1} ',1)
                      if not line.startswith('HX4 ') else line.replace('HX4 0 ',f'HX4 {i} '),file=stdout)
        z=np.zeros(128,'f');z[1]=1+(.001 if arm.name=='candidate' else 0)
        for j in (0,1):z.tofile(arm/f'{j}.z')
    info=dict(v=128,bundle='a'*64,stride=1769472)
    src=Path(q4.__file__).resolve().parents[2]
    import subprocess
    for mode in ('shadow','serial62','mix62'):
        args=['profile',src,root/'probe',root,root/'r4',root/'tokens',root/mode,'32',mode]
        with patch.object(sys,'argv',list(map(str,args))),patch.object(q4,'identity',return_value=info),patch.object(subprocess,'run',fake),contextlib.redirect_stdout(io.StringIO()):
            runpy.run_path(str(Path(__file__).with_name('profile.py')),run_name='__main__')
        assert (root/mode/'profile-r4.json').is_file()
print('PASS simulated profiler 3 modes x 2 widths x 3 arms')
