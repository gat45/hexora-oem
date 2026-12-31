"""Cross-check compiled C++ against Blood output and an independent Python replay."""
import os
from pathlib import Path
import subprocess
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
import hx52 as h


class Routing(unittest.TestCase):
    def test_native(self):
        if not os.environ.get('HX52_FORK'):
            self.skipTest('set HX52_FORK for C++ cross-check')
        root=Path(os.environ['HX52_FORK']).resolve()
        with tempfile.TemporaryDirectory() as tmp:
            trace=Path(tmp)/'router'
            exe=Path(tmp)/'test'
            subprocess.run(['g++','-std=c++17','-pthread','-O2','-Wall','-Wextra','-Werror',
                            '-I'+str(root/'src'),str(root/'tests/test-hx52.cpp'),'-o',str(exe)],check=True)
            policy=h.policy()
            subprocess.run([str(exe),policy,str(trace)],check=True)
            s=trace.read_text()
            info=h.audit(s,policy)
            self.assertEqual(info['events'],320)
            self.assertEqual(info['fallback'],40)
            self.assertEqual(info['used'],{0:120,1:80,2:120})
            for bad in (s.replace('used=0 exact=0','used=1 exact=0',1),
                        s.replace('index=-1','index=1',1),s+s,
                        s.replace('elapsed_us=100','elapsed_us=101',1)):
                with self.assertRaises(ValueError):
                    h.audit(bad,policy)
            with self.assertRaisesRegex(ValueError,'RT2'):
                h.audit(s,policy,set())

    def test_p4_block(self):
        ref=('qwen','p4',tuple(range(32)))
        other=('qwen','p4',tuple(list(range(15))+[17]*17))
        with self.assertRaisesRegex(ValueError,'index=15'):
            h.compare(ref,other)
        with patch.object(h,'verify',side_effect=[(ref,{}),(other,{})]) as check:
            with self.assertRaisesRegex(ValueError,'index=15'):
                h.campaign(SimpleNamespace(cmd='replay',out=Path('fixture'),prompts=[4]))
            self.assertEqual(check.call_count,2)

    def test_control_only(self):
        text=''.join(f'HX52 epoch=1 layer={i} rows=1 index=-1 choice=0 used=0 exact=1 window_us=5 collect_us=3 elapsed_us=8\n' for i in range(40))
        self.assertEqual(h.audit(text,'0'*169)['used'],{0:40})
        with self.assertRaises(ValueError):
            h.audit(text.split('\n',1)[1],'0'*169)

    def test_c6_refused_before_adb(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            token=root/'fixture'
            token.write_text('test')
            args=SimpleNamespace(adb='adb',serial='phone',token_file=token,out=root/'new',
                                 case='C6',env=[],persistent=False,hx52_table=h.policy())
            with patch.object(h.hx.subprocess,'run') as adb:
                with self.assertRaisesRegex(ValueError,'C0'):
                    h.hx.cmd_capture(args)
                adb.assert_not_called()


if __name__=='__main__':
    unittest.main()
