"""python test_policy.py FORK -- host-only, read-only on the source tree."""
from pathlib import Path
import tempfile,subprocess,sys
from policy import cache,config,CPP
root=Path(sys.argv[1])
s=(root/CPP/'moe_config.h').read_text()
a=s.index('inline std::string scaled_qwen4_layer_windows(')
s=s[s.index('inline constexpr int32_t kQwen4Q2kLayerWindowsBase['):s.index('\n}',a)+2]
with tempfile.TemporaryDirectory() as d:
    p=Path(d)
    (p/'cache.hpp').write_text(cache((root/'src/hx47.hpp').read_text()))
    src='#include "cache.hpp"\n#include <cassert>\n#include <sstream>\n'+config(s)+r'''
int main(){
    unsetenv("HEXORA_Q40_DEMAND");
    assert(scaled_qwen4_layer_windows(3840)==original_qwen4_layer_windows(3840));
    std::string demand="1000000";
    for(int i=1;i<40;i++)demand+=",0";
    setenv("HEXORA_Q40_DEMAND",demand.c_str(),1);
    for(int w=8;w<=256;w++){
        std::istringstream input(scaled_qwen4_layer_windows(40*w));
        int sum=0;
        for(int i=0;i<40;i++){
            int layer,n; char sep;
            if(i)assert((input>>sep)&&sep==',');
            assert((input>>layer>>sep>>n)&&sep==':'&&layer==i&&n>=8&&n<=256);
            sum+=n;
        }
        assert(sum==40*w);
    }
    setenv("HEXORA_Q40_DEMAND","1,-1",1);
    assert(scaled_qwen4_layer_windows(3840).empty());
    for(auto mode:{"0","1"}){
        setenv("HEXORA_HX47_FREQ",mode,1);
        hx47::Cache c;
        hx47::Work w;
        for(int i=0;i<10000;i++){
            w.pos={i%255,255};
            auto plan=c.reserve(w);
            assert(plan.slot[0]!=plan.slot[1] && (!i||!plan.load[1]));
        }
    }
}'''
    (p/'test.cpp').write_text(src)
    for n in (2,32):
        subprocess.run(['g++','-std=c++17','-Wall','-Wextra','-Werror','-fsanitize=undefined',
                        f'-DHX47_CACHE_SLOTS={n}',p/'test.cpp','-o',p/'test'],check=True)
        subprocess.run([p/'test'],check=True)
print('PASS windows 8..256, bad demand, pinned GPU hits, capacities 2/32')
