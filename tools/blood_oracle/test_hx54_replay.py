"""Blood verifier tests for HX54 trace evidence and fault injection."""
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

from hx54_replay import check_folder, parse_trace

HERE = Path(__file__).resolve().parent
EXE = HERE / 'oracle'
TOP = ' '.join(f'{i}:{16 - i}' for i in range(16))


def fixture():
    lines = ['G T1 1 0 1 0']
    for i in range(32):
        if i == 15:
            lines += ['P 35 1 0.8 0 1', 'E 3', 'D 15 0 999',
                      f'L 15 999 15 0 33 {TOP}', 'V 15 1 0 1 1 0 34',
                      'R 15 34 34', 'E 99', 'D 15 0 999',
                      f'L 15 999 15 1 34 {TOP}', 'V 15 1 0 1 0 1 34']
        else:
            lines.append(f'L {i} -1 {i} 0 {i} {TOP}')
        lines.append(f'C {i} {i} {i + 20}')
    lines.append('M 3 0 2 18446744073709551615 18446744073709551615')
    return '\n'.join(lines)


class Tests(unittest.TestCase):
    def write(self, root, trace, tokens=None):
        (root / 'hx54.trace').write_text(trace)
        (root / 'p4.json').write_text(json.dumps(dict(tokens=tokens or list(range(32)))))

    def test_synthetic_pass(self):
        parsed = parse_trace(fixture(), list(range(32)), 'T1')
        self.assertEqual((parsed['tokens'], parsed['commits'], parsed['steps']), (32, 32, 2))
        self.assertEqual((parsed['proposals'], parsed['matched'], parsed['rejected']), (2, 0,2))
        self.assertEqual((parsed['zero_steps'], parsed['checkpoints'], parsed['restores']), (2, 1, 1))
        self.assertEqual(parsed['copies'], 1)

    def test_oracle_accepts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.write(root, fixture())
            row = check_folder(root, EXE, 'T1')
            self.assertEqual((row['steps'], row['restores'], row['copies']), (2, 1, 1))

    def test_faults_rejected(self):
        faults = {
            'copy_changed': ('18446744073709551615 18446744073709551615',
                             '18446744073709551615 18446744073709551614'),
            'copy_duplicate': ('M 3 0 2 18446744073709551615 18446744073709551615',
                               'M 3 0 2 18446744073709551615 18446744073709551615\n'
                               'M 3 0 2 18446744073709551615 18446744073709551615'),
            'verify_width': ('V 15 1 0 1 0 1 34', 'V 15 2 0 1 0 1 34'),
            'restore_pair': ('R 15 34 34', 'R 14 34 34'),
            'commit_token': ('C 15 15 35', 'C 15 16 35'),
        }
        for name, (old, new) in faults.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                trace = fixture()
                self.assertIn(old, trace)
                self.write(root, trace.replace(old, new, 1))
                with self.assertRaises(ValueError):
                    check_folder(root, EXE, 'T1')

    def test_http_token_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tokens = list(range(32))
            tokens[15] = 99
            self.write(root, fixture(), tokens)
            with self.assertRaises(ValueError):
                check_folder(root, EXE, 'T1')


if __name__ == '__main__':
    unittest.main()
