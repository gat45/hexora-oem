"""Generate the separate Q4_0 threshold fix. Never change other model defaults."""
from pathlib import Path
import difflib,sys
from overlay import once
CPP='Android-App/MobiInfer-Android/app/src/main/cpp/'

def config(s):
    s=once(s,'        if (!in.compact_profile() && in.cache_slots <= 140) {',
           '''        if (in.is_q4_0_layer && in.cache_slots <= 64) return 0.20f;
        if (!in.compact_profile() && in.cache_slots <= 140) {''')
    s=once(s,'''            if (false && is_q4_0) {
                // Q4_0 inherits the Q2_K shape, rescaled to its actual decode window width.
                if (cache_slots >= 8) {
                    return scaled_qwen4_layer_windows(cache_slots * 40);
                }
            } else if (cache_slots == 172 && prefetch == 16) {''',
           '''            if (!is_q4_0 && cache_slots == 172 && prefetch == 16) {''')
    s=once(s,'''    (void) is_q4_0; // Q4_0 inherits the compact profile via qwen4_q2k_16g.
    return qwen4_q2k_16g &&''','''    return !is_q4_0 && qwen4_q2k_16g &&''')
    s=s.replace('use the same compact Qwen4 profile as Q2_K.', 'are identified independently of Q2_K.')
    return once(s,'''    // Q4_0 external experts inherit the compact Qwen4 DFlash default profile (same as Q2_K):
    // fixed draft n_max=6, hc_group_norm=1, no adaptive shrink to 3 drafts on Q4_0.''',
                '''    // Q4_0 uses HC=2. Fixed depth 3; adaptive depth depends on the budget.''')

def runtime(s):
    s=once(s,'// HX45 control and shadow must have identical memory and routing policies.',
           '// Control keeps native defaults. Only active HX paths require exclusive slots.')
    s=once(s,'// Q4_0 inherits the same 16 GB compact Qwen4 profile as Q2_K (DFlash + layer-windows).',
           '// Only Q2_K uses the compact profile.')
    return once(s,'        const float eff_p_min  = mobiinfer::resolve_draft_p_min(cfg_draft_p_min, auto_p_min);',
        '''        const float eff_p_min  = mobiinfer::resolve_draft_p_min(cfg_draft_p_min, auto_p_min);
        if (is_q4_0_layer) {
            LOGi("HXQ40 physical_slots=%d auto_p_min=%.6f effective_p_min=%.6f adaptive=%d base=%d cap=%d hc=%d",
                int(physical_cache_slots), auto_p_min, eff_p_min, int(resolved_adaptive),
                int(resolved_n_base), int(resolved_n_max), int(cfg_hc_group_norm));
        }''')

def build(root):
    out=[]
    for f,fn in [('moe_config.h',config),('moe_runtime.cpp',runtime)]:
        path=CPP+f
        s=(root/path).read_text(encoding='utf-8')
        out.extend(difflib.unified_diff(s.splitlines(True),fn(s).splitlines(True),'a/'+path,'b/'+path))
    return ''.join(out)

if __name__=='__main__':
    patch=build(Path(sys.argv[1]))
    with open(sys.argv[2],'x',encoding='utf-8',newline='') as f:f.write(patch)
