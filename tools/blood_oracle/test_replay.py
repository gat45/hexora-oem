"""Integration and fault injection with archived data. No writes in the archive."""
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
from replay import Replay

HERE = Path(__file__).resolve().parent
DATA = HERE.parents[1]/'artifacts/cache_oracle_20261230/routes_pager_persistent'
EXE = HERE/'oracle'


class Tests(unittest.TestCase):
    def test_persistent(self):
        checker = Replay()
        rows = [checker.prompt(DATA/f'p{i}') for i in range(10)]
        checker.check(EXE)
        for k, expected in dict(windows=7851, misses=13440, verify=188, tokens=320,
                                rollback_rows=12, zero_steps=94, pager_ops=37).items():
            self.assertEqual(sum(r[k] for r in rows), expected)

    def test_mutations(self):
        for fault in ('duplicate_id','missing_layer','wrong_rollback','wrong_count','C6','C5'):
            with self.subTest(fault=fault), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                for suffix in ('txt','hx47log','pagerlog','json'):
                    f = 'p0.'+suffix
                    (root/f).write_bytes((DATA/f).read_bytes())
                case = None
                if fault in ('duplicate_id','missing_layer'):
                    path = root/'p0.txt'
                    lines = path.read_text().splitlines()
                    if fault == 'missing_layer':
                        lines = [l for l in lines if l.split()[1:3]!=['1','0']]
                    else:
                        i = next(i for i,l in enumerate(lines) if l.startswith('RT2 ') and l.split()[5]=='1')
                        p = lines[i].split()
                        p[8] = p[7]
                        lines[i] = ' '.join(p)
                    path.write_text('\n'.join(lines))
                elif fault == 'wrong_rollback':
                    path = root/'p0.json'
                    data = json.loads(path.read_bytes())
                    data['timings']['draft_rollback_rows'] = 9
                    path.write_text(json.dumps(data))
                elif fault == 'wrong_count':
                    path = root/'p0.pagerlog'
                    path.write_text(path.read_text().replace('resident=82 ', 'resident=85 ', 1))
                else:
                    # Synthetic decision injected into a private copy, never a device result.
                    case = fault
                    (root/'qwen.log').write_text('decode-protection: enabled=1 path=shared '
                                                 'layer=2 eligible=1 hits=5 free_fills=2 delta=1 replace=1')
                with self.assertRaises(ValueError):
                    checker = Replay()
                    checker.prompt(root/'p0', case)
                    checker.check(EXE)


if __name__ == '__main__':
    unittest.main()
