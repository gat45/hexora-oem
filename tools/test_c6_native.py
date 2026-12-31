"""Run against the source tree used to build the APK. Requires a C++17 host compiler."""
import argparse
from pathlib import Path
import subprocess
import tempfile

_P = Path(__file__).resolve().parent
while not (_P / ".git").exists() and _P.parent != _P:
    _P = _P.parent
_T = _P / ".tmp"
_T.mkdir(exist_ok=True)
tempfile.tempdir = str(_T)
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('fork', type=Path)
    parser.add_argument('--cxx', default='g++')
    args = parser.parse_args()
    src = args.fork.resolve()/'src'
    code = (src/'llama-moe-slot-prefill.cpp').read_text(encoding='utf-8')
    for gate in ('if (replace_decode && !plan.delta_misses.empty()',
                 'const bool want_tail_promote = replace_decode &&',
                 'replace_decode = allow_prefill_replacement(tail_refresh, protect_decode)',
                 'const bool allow_evict = allow_prefill_replacement(eligible, protect_decode)'):
        if gate not in code:
            raise RuntimeError('missing gate '+gate)
    start = code.index('static bool protect_decode_on_prefill()')
    end = code.index('static evict_override ', start)
    with tempfile.TemporaryDirectory() as tmp:
        cpp = Path(tmp)/'test.cpp'
        exe = Path(tmp)/'test.exe'
        cpp.write_text('#include "llama-moe-slot-manager.h"\n#include <cassert>\n'
                       '#include <cstdlib>\n#include <string>\n'+code[start:end]+TEST)
        subprocess.run([args.cxx, '-std=c++17', '-Wall', '-Wextra', '-pthread',
                        '-I', str(src), str(cpp), '-o', str(exe)], check=True)
        subprocess.run([str(exe)], check=True)
    print('PASS native manager and extracted policy gates (host only)')


TEST = r"""
int main(){
    using M=llama_moe::slot_manager;
    for (auto v: {"0","1","10","false",""}) {
        setenv("LLAMA_MOE_PREFILL_PROTECT_DECODE", v, 1);
        const bool p=protect_decode_on_prefill();
        assert(p==(std::string(v)=="1"));
        assert(!allow_prefill_replacement(false,p));
        for(int n: {2,80,120,160}){
            std::mutex mu;
            M m(mu,256,n,n,true);
            std::lock_guard<std::mutex> g(mu);
            for (int i=0;i<n;++i){
                auto r=m.acquire_free_no_evict(i,{1,0});
                assert(r.owner && m.complete(r.request));
            }
            auto r=allow_prefill_replacement(true,p) ? m.acquire(n,{2,0},M::origin::prewarm,true) : m.acquire_free_no_evict(n,{2,0});
            assert(r.owner==!p);
            if(p){
                for(int i=0;i<n;++i)assert(m.resident_slot(i)>=0);
                assert(m.acquire(n,{3,0},M::origin::demand,true).owner);
            }
        }
    }
}
"""

if __name__ == '__main__':
    main()
