"""python test_adaptive.py FORK (before patch). Only writes a temporary tree."""
from pathlib import Path
import tempfile,sys,subprocess,shutil,os

source=r'''
#include <cassert>
#include "hx_dflash.h"
int main() {
    common_speculative_adaptive_config cfg{};
    cfg.enabled=true; cfg.p_min_base=.30f; cfg.p_min_ext=.25f;
    common_speculative_adaptive_state stock;
    stock.reset(cfg);
    hx_dflash_policy h;
    auto p=stock.plan_step(cfg,6,-1,96);
    h.apply(p,false,0);
    assert(p.p_min==.30f && p.n_max==5);
    h.enabled=true;
    for(int count: {0,4}) {
        for(int i=0;i<4;i++) {
            h.mark(4); h.observe(count); h.observe(count);
            if(i<3)assert(h.level==(count?2:1));
        }
        assert(h.level==(count?1:2));
    }
    for(int i=0;i<4;i++){h.mark(4);h.observe(4);}
    assert(h.level==0);
    stock.n_cur=6;
    auto long_plan=stock.plan_step(cfg,6,-1,96);
    h.apply(long_plan,false,0);
    assert(long_plan.p_min==.50f && long_plan.n_max==6 && long_plan.p_min_ext==.50f);
    h.reset();
    for(int i=0;i<4;i++){h.mark(5);h.observe(3);}
    assert(h.level==1);
    h.mark(7);h.observe(1);h.mark(2);h.observe(3);assert(!h.cycles);
    h.mark(5);h.reset();h.observe(5);assert(!h.cycles);
    h.mark(6);h.observe(0);
    for(int i=0;i<3;i++){h.mark(1);h.observe(1);}
    assert(h.level==2); // 3/9, not mean(0,1,1,1)
    for(int w:{32,64,96,108,140,192})for(int cap=1;cap<=6;cap++){
        auto a=stock.plan_step(cfg,cap,.90f,w,true);
        const int before=a.n_max;
        h.apply(a,false,0);
        assert(a.n_max==std::min(3,before) && a.p_min==.90f);
        common_speculative_io_adaptive_state io{};
        common_speculative_io_adaptive_config ic{};
        ic.enabled=true;
        io.reset();
        auto b=common_speculative_plan_step_io_adaptive(cfg,ic,io,cap,-1,w,7);
        const int depth=b.n_max;
        h.apply(b,true,0);
        assert(b.n_max==depth && (depth==0 || b.p_min>=.80f));
    }
    auto q=stock.plan_step(cfg,6,-1,108);
    h.apply(q,false,4);assert(q.n_max==4);
    q.n_max=0;q.p_min=.30f;h.apply(q,true,0);assert(!q.n_max && q.p_min==.30f);
}
'''
root=Path(sys.argv[1]).resolve()
patch=Path(__file__).resolve().with_name('adaptive.patch')
with tempfile.TemporaryDirectory() as d:
    work=Path(d)
    for path in ('tools/server/server-context.cpp','common/common.h','common/speculative.cpp','common/speculative-adaptive.h',
                 'common/common-runtime-config.h','Android-App/MobiInfer-Android/app/src/main/cpp/moe_runtime.cpp'):
        (work/path).parent.mkdir(exist_ok=True,parents=True)
        shutil.copyfile(root/path,work/path)
    for flags in (['--check'],[]):
        subprocess.run(['git','apply',*flags,patch],cwd=work,check=True)
    (work/'test.cpp').write_text(source)
    exe=work/('test.exe' if os.name=='nt' else 'test')
    subprocess.run([os.environ.get('CXX','g++'),'-std=c++17','-Wall','-Wextra','-Werror',
                    '-Icommon','test.cpp','-o',exe],cwd=work,check=True)
    subprocess.run([exe],check=True)
print('PASS patch, native plan/IO, caps 1..6, W=32..192, feedback, reset and no-spec')

import json
from p1p2 import PROMPTS,analyze
with tempfile.TemporaryDirectory() as d:
    p=Path(d)
    for name,_,n in PROMPTS:
        (p/(name+'.json')).write_text(json.dumps(dict(prompt=name,limit=n,ok=True,
            completion_tokens=n,wall_us=6000000,decode_tps=8.0)))
    log='HXDF clock task=3 tokens=48 batches=31 us=4700000\nHXDF clock task=5 tokens=64 batches=34 us=3150000'
    result=analyze(p,log)
    assert result['P1']['native_tok_s']==10 and result['P2']['native_tok_s']==20
    for bad in (log+log,log.replace('64','63'),log.replace('task=5','task=3'),
                log.replace('3150000','0'),log+'\nHXDF plan'):
        try: analyze(p,bad)
        except ValueError: continue
        raise AssertionError('false pass')
print('PASS synthetic P1/P2 clock receipts, count, duplicate, time and trace rejection')
