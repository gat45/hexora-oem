import contextlib
import io
import json
from pathlib import Path
import tempfile

_P = Path(__file__).resolve().parent
while not (_P / ".git").exists() and _P.parent != _P:
    _P = _P.parent
_T = _P / ".tmp"
_T.mkdir(exist_ok=True)
tempfile.tempdir = str(_T)
import unittest
from unittest.mock import patch
from types import SimpleNamespace
import hx51 as h


def sample(us,tokens=(1,2)):
    return ({'timings':{'prompt_ms':1,'predicted_ms':us/1000-1},'validated_tps':1},
            {'prompt':'same','tokens':tokens,'model':'Q4_0'})


class Test(unittest.TestCase):
    def test_select(self):
        for winner, times in enumerate(([10000,15000,14000],[15000,9000,11000],[15000,10000,8000])):
            s=h.Supervisor()
            for n in range(3):
                self.assertEqual(s.decide(1,1,1000000)['choice'],'htp')
                for i,t in enumerate(times):
                    s.observe(1,i,sample(times[0]),sample(t))
            self.assertEqual(s.decide(1,1,1000000)['choice'],h.MODES[winner])
            self.assertEqual(s.decide(1,3,1000000)['choice'],'htp')
            self.assertEqual(s.decide(2,1,1000000)['choice'],'htp')
            with self.assertRaises(ValueError):
                s.observe(1,1,sample(1),sample(1,[2,1]))
            self.assertNotEqual(s.decide(1,1,1000000)['choice'],'cpu71')

    def test_edges(self):
        costs=[[8,25,-1]]*20+[[20,5,-1]]*20
        self.assertEqual(h.temporal(costs)['us'],560)
        edges=[[0,10,-1],[10,0,-1],[-1,-1,0]]
        self.assertEqual(h.temporal(costs,edges)['us'],270)
        with self.assertRaises(ValueError):
            h.temporal(costs[:-1])
        with self.assertRaises(ValueError):
            h.temporal([[-1,-1,-1]]*40)

    def test_modes(self):
        h.evidence(0,'','')
        h.evidence(1,'HX47 joined_n layer=0 epoch=3 keep=7 cpu_n=1 cpu_ids=1,2','')
        gpu='\n'.join(f'HX47P arm=4 epoch=1 layer={i} rows=1' for i in range(40))
        h.evidence(2,'',gpu)
        for k in (0,1,2):
            with self.assertRaises(ValueError):
                h.evidence(k,'',gpu.splitlines()[0])

    def test_device_loop(self):
        with tempfile.TemporaryDirectory() as tmp:
            args=SimpleNamespace(out=Path(tmp)/'new',prompts=[0],rounds=4)
            calls=[]
            def run(args,pi,i,dest):
                calls.append(i)
                return sample([20000,13000,10000][i])
            with patch.object(h,'sensors',return_value=(0,1200000)),patch.object(h,'capture',run),contextlib.redirect_stdout(io.StringIO()):
                h.run(args)
            self.assertEqual(calls, [0,1,2,1,2,0,2,0,1,2,0])
            self.assertEqual(json.loads((args.out/'hx51.jsonl').read_text().splitlines()[-1])['selected'],'gpu62')

    def test_cleanup_after_forward_failure(self):
        # ADB double. Both files already exist. Exactly one restore per file.
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            token=root/'token'
            token.write_text('fixture')
            calls=[]
            buf=None
            def fake(cmd,**kw):
                nonlocal buf
                calls.append(cmd[-1])
                if 'forward' in cmd:
                    raise RuntimeError('forward failed')
                if 'test ! -L' in cmd[-1]:
                    return SimpleNamespace(stdout=b'saved\n')
                if kw.get('input') is not None:
                    buf=kw['input']
                return SimpleNamespace(stdout=buf or b'')
            args=SimpleNamespace(adb='adb',serial='phone',token_file=token,out=root/'run',
                                 case='C0',env=[])
            with patch.object(h.subprocess,'run',fake),self.assertRaisesRegex(RuntimeError,'forward failed'):
                h.hx.cmd_capture(args)
            restores=[c for c in calls if 'mv -f ' in c]
            self.assertEqual(len(restores),2)
            self.assertTrue(all(any(k in c for c in restores) for k in (h.hx.RUNTIME,h.hx.ENV)))

    def test_archive(self):
        root=h.HERE.parents[1]/'artifacts/cache_oracle_20261230/routes_pager_persistent'
        result=h.replay(root)
        self.assertEqual((result['passes'],result['isolated_l39'],result['misses']),(196,11,13440))
        self.assertEqual(result['total_demand_ns'],13668365608)


if __name__=='__main__':
    unittest.main()
