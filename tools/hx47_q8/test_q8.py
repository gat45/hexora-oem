import tempfile, subprocess, unittest, sys, json
from pathlib import Path
from run_hx47_q8_matrix import configuration, CASES, analyze

class TestQ8(unittest.TestCase):
    def test_restore(self):
        with tempfile.TemporaryDirectory() as d:
            def app(cmd,data=None):
                return subprocess.run(['sh','-c',cmd],cwd=d,input=data,check=True,capture_output=True).stdout
            p=Path(d)/'env'
            for original in (None,b'old\x00\n'):
                if original: p.write_bytes(original)
                with self.assertRaises(RuntimeError):
                    with configuration(app,'env',b'new','abc'):
                        self.assertEqual(p.read_bytes(),b'new')
                        raise RuntimeError()
                self.assertEqual(p.read_bytes() if p.exists() else None,original)

    def test_matrix(self):
        from hx47_swiglu40 import STAGES
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            (p/'response.json').write_text(json.dumps(dict(tokens=list(range(32)),timings=dict(draft_n=12,predicted_ms=3000))))
            (p/'runtime.log').write_text('HX47P test')
            for arm,q,s in CASES:
                a=1 if arm=='htp' else 5
                lines=[f'HX47T1 {a} 80 1','BEGIN 1 2']
                for l in range(40):
                    k=f'epoch=1 layer={l}'
                    lines.append(f'HX47P arm={a} {k} rows=2 window_us=1 wait_us=0 gpu_us=0 bytes=0 kernel_ns={a-1} cache=1 slots=80 hits=16 cross=0 evictions=0 q8={q} stages={s}')
                    for r in range(2):
                        if s:
                            for st in STAGES:
                                lines.append(f'HX47S {k} row={r} q8={q} stage={st} unequal=0 rank=-1 index=-1 ref=0 gpu=0 max_abs=0 rel_l2=0 ulp=0 nrel=0')
                        if a==5:
                            lines.append(f'HX47O {k} row={r} unequal=0 max_abs=0 rel_l2=0')
                    for r in range(2):
                        lines.append(f'ROUTE {l} {r} '+' '.join(f'{i}:{i}:3f800000' for i in range(8)))
                (p/'top8.txt').write_text('\n'.join(lines+['END 1','']))
                self.assertTrue(analyze(p,arm,q,s)['exact'])
                if a==5:
                    with self.assertRaises(ValueError): analyze(p,arm,1-q,s)

if __name__=='__main__':
    sys.path.insert(0,str(Path(sys.argv.pop(1))/'tools'))
    unittest.main()
