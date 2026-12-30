"""Compile the actual defaults from the caller's OEM tree before applying the supplement."""
from q40_defaults import *
import subprocess,tempfile
root=Path(sys.argv[1])
s=config((root/CPP/'moe_config.h').read_text(encoding='utf-8'))
src='#include <algorithm>\n#include <cassert>\n'+s[s.index('struct DraftDefaultsInput'):s.index('// Conditional Dynamic DDTree')]+r'''
int main(){
    DraftDefaultsInput in;
    in.is_dflash=in.qwen4=in.is_q4_0_layer=true;
    for(int slots=0;slots<=256;slots++){
        in.cache_slots=slots;
        float p=default_draft_p_min(in);
        assert(p==(!slots?0.f:slots<=64?.20f:slots<=140?.30f:0.f));
        assert(resolve_draft_p_min(0.f,p)==0.f && resolve_draft_p_min(.9f,p)==.9f);
    }
    assert(default_draft_n_max(in)==3 && default_hc_group_norm(in)==2);
    assert(default_adaptive_draft_enabled(in) && default_adaptive_draft_p_min_ext(in)==.25f);
    assert(default_adaptive_draft_n_base(in,11200)==5 && default_adaptive_draft_n_max_cap(in,11200)==6);
    in.is_q4_0_layer=false;in.cache_slots=64;
    assert(default_draft_p_min(in)==.30f);
    in.is_q2k_layer=true;
    assert(default_draft_p_min(in)==.20f && default_draft_n_max(in)==6 && default_hc_group_norm(in)==1);
}'''
with tempfile.TemporaryDirectory() as d:
    exe=Path(d)/'q40'
    subprocess.run(['g++','-std=c++17','-Wall','-Wextra','-Werror','-x','c++','-','-o',exe],input=src,text=True,check=True)
    subprocess.run([exe],check=True)
print('PASS Q4_0 0..256, explicit overrides, fixed/adaptive, Q3_K and Q2_K controls')
