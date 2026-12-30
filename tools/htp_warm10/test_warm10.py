from warm10 import *
import unittest,tempfile

class Tests(unittest.TestCase):
    def test_schedule(self):
        results=[]
        for rep in range(6):
            for arm,order in schedule(rep):
                for j,i in enumerate(order):
                    prime=arm in ('native','profile') and j<3
                    results.append(dict(id=i,index=j,rep=rep,arm=arm,phase='prime' if prime else arm,
                        tokens=[i]*32,validated=20 if arm=='native' else 10,
                        demand=dict(miss_pct=20),oracle=dict(exact=True)))
        self.assertEqual(len(results),336)
        self.assertEqual(summarize(results,6)['median_paired_pct'],100)
        results[-1]['tokens']=[999]
        with self.assertRaises(ValueError): summarize(results,6)

    def test_trace(self):
        lines=[f'HX47W epoch=3 layer={l} rows=2 window=1 managed=1 unique=10 miss=3 pending=2 bytes=1 wall_ns=10 pread_ns=20' for l in range(40)]
        self.assertEqual(demand('\n'.join(lines))['miss_pct'],30)
        for bad in [lines[:-1], lines+lines[:1],lines+['step-error']]:
            with self.assertRaises(ValueError): demand('\n'.join(bad))

    def test_restore(self):
        with tempfile.TemporaryDirectory() as d:
            def app(cmd,data=None):
                return subprocess.run(['sh','-c',cmd],cwd=d,input=data,check=True,capture_output=True).stdout
            p=Path(d)/'env'
            p.write_bytes(b'old')
            with self.assertRaises(RuntimeError):
                with configuration(app,'env',b'new','abc'):
                    raise RuntimeError
            self.assertEqual(p.read_bytes(),b'old')

if __name__=='__main__': unittest.main()
