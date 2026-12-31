import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import paired as p

class Trials(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        for group in ('speed','profile'):
            for arm in p.ARMS:
                d=self.root/group/arm
                d.mkdir(parents=True)
                env=p.settings(arm)
                (d/'debug_env_actual.txt').write_text('\n'.join(k+'='+v for k,v in env.items()))
                path=env.get('HEXORA_HX62_DRAFT','base.gguf')
                log='HX61 fixed adaptive=0 io=0\n'
                if arm=='bounded':
                    log+='HX61 bounded rows=2\n'
                if arm.startswith('stage'):
                    log+='HX62 requested '+Path(path).name+'\n'
                (d/'qwen.log').write_text(log+'MoE runtime: draft = '+path+' (n_max=2 p_min=0.65)')
                t=dict(predicted_n=32,cache_n=0,predicted_ms=1000)
                if arm!='greedy':
                    t.update(draft_n=1,draft_steps=1,draft_verify_rows=2,draft_rollback_rows=0,draft_n_accepted=1)
                r=dict(model='q',prompt='test',tokens=list(range(32)),stop=True,truncated=False,
                       stop_type='limit',tokens_predicted=32,timings=t,
                       generation_settings={'speculative.types':'draft-dflash','temperature':0,'seed':42})
                (d/'p4.json').write_text(json.dumps(r))
                for ext in ('.txt','.hx47log','.pagerlog'):
                    (d/('p4'+ext)).touch()
        self.layers=[dict(miss=1,bytes=1,wall_ns=1,pread_ns=1) for _ in range(40)]
    def compare(self):
        with patch.object(p,'audit',return_value=dict(layers=self.layers)):
            return p.compare(self.root,4)
    def test_pair(self):
        self.assertEqual(self.compare()['stage1']['validated_tps'],31)
    def test_incomplete(self):
        self.layers.pop()
        self.assertRaisesRegex(ValueError,'incomplete',self.compare)
    def test_tokens(self):
        f=self.root/'speed/stage2/p4.json'
        r=json.loads(f.read_text())
        r['tokens'][15]=1298
        f.write_text(json.dumps(r))
        self.assertRaisesRegex(ValueError,'mismatch at 15',self.compare)
    def test_draft(self):
        f=self.root/'profile/stage1/qwen.log'
        f.write_text(f.read_text().replace('stage1','stage2'))
        self.assertRaisesRegex(ValueError,'wrong Universal',self.compare)
    def test_empty_trace(self):
        self.assertRaises((ValueError,AssertionError),p.audit,'','','')

if __name__=='__main__':
    unittest.main()
