import contextlib
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import hx53 as h

GOOD="""Q 1 4 20 100 100 64
R 1 4 20 110 190 64
D 1 4 20 200 200 0
H 1 4 20 220 230 64
"""


class Test(unittest.TestCase):
    def test_trace(self):
        r=h.events(GOOD,{(1,4):[20]})
        self.assertEqual((r['hits'],r['used_bytes'],r['before_demand_ns']),(1,64,80))
        self.assertFalse(r['overlap_proven'])
        self.assertIsNone(r['overlap_ns'])
        ov=h.events(GOOD,{(1,4):[20]},{(1,4):[(120,150)]})
        self.assertEqual(ov['overlap_ns'],30)
        self.assertEqual(h.intervals_overlap(110,190,[(120,150),(180,220)]),40)
        for bad in (GOOD+GOOD,GOOD.replace('190 64','190 32'),GOOD.replace('220','150'),
                    GOOD.split('R')[0]):
            with self.assertRaises(ValueError):
                h.events(bad,{(1,4):[20]})
        with self.assertRaises(ValueError):
            h.events(GOOD,{})
        late=h.events('Q 1 4 20 10 10 64\nD 1 4 20 30 30 0\nR 1 4 20 20 40 64',{})
        self.assertEqual((late['late'],late['unused_bytes'],late['before_demand_ns']),(1,64,10))

    def test_no_c6(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            token=root/'fixture'
            token.write_text('fixture')
            args=SimpleNamespace(adb='adb',serial='phone',token_file=token,out=root/'new',
                                 case='C6',env=[],persistent=False,hx53=True)
            with patch.object(h.hx.subprocess,'run') as adb:
                with self.assertRaisesRegex(ValueError,'HX53 requires'):
                    h.hx.cmd_capture(args)
                adb.assert_not_called()

    def test_balanced(self):
        calls=[]
        def sample(dest,pi,case,enabled,clean):
            calls.append((case,enabled,clean))
            dest.mkdir()
            (dest/'sensors.json').write_text('[[0,1200000],[0,1200000]]')
            return ('m','p4',(1,2)),dict(tps=12 if enabled else 10,backed_chunks=85,stage={'hits':1})
        with tempfile.TemporaryDirectory() as tmp, patch.object(h,'verify',sample),contextlib.redirect_stdout(io.StringIO()) as out:
            h.experiment(SimpleNamespace(cmd='replay',out=Path(tmp),prompts=[4],repeats=2))
        self.assertEqual([x[1] for x in calls],[False]*2+[False,True,True,False]*2)
        self.assertAlmostEqual(json.loads(out.getvalue().splitlines()[-1])['median_gain_pct'],20)
        self.assertEqual(len(calls),10)

    def test_rollback_divergence(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(h,'verify',side_effect=[
                (('m','p',tuple(range(32))),{}),(('m','p',tuple(range(15))+tuple(range(16,33))),{})]):
            folder=Path(tmp)/'p4-reference'
            folder.mkdir()
            (folder/'sensors.json').write_text('[[0,1200000],[0,1200000]]')
            with self.assertRaisesRegex(ValueError,'first token difference=15'):
                h.experiment(SimpleNamespace(cmd='replay',out=Path(tmp),prompts=[4],repeats=2))


if __name__=='__main__':
    unittest.main()
