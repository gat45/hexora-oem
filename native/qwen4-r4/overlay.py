"""Generate an additive diff for the caller's exact fork. Never edit the tree."""
import difflib,sys
from pathlib import Path
here=Path(__file__).resolve().parent
def once(s,old,new):
    if s.count(old)!=1: raise ValueError('ambiguous or missing anchor '+old)
    return s.replace(old,new)

def graph(s):
    if 'hx47_launch(' not in s or 'hx45_shadow(' not in s:raise ValueError('HX45/47 absent')
    old='const bool has_loras = loras && !loras->empty();'
    code='''
    const bool any_loras = loras && !loras->empty();
    const bool head_r4 = any_loras && arch == LLM_ARCH_QWEN4EXP && hx_r4::output_only(loras);
    const bool has_loras = any_loras && !head_r4;
    if (il == 0 && head_r4) LLAMA_LOG_INFO("HXNS head-only R4 eligible\\n");'''
    # Include outside all namespaces and methods.
    s=once(s,'#include "llama-model.h"','#include "llama-model.h"\n#include "hx_r4.hpp"')
    s=once(s,old,code.strip())
    # Preserve canonical name lookup, including .dec views.
    return s.replace('has_loras ? lora_base_name(', 'any_loras ? lora_base_name(')

def slot(s):
    s=once(s,'using namespace llama_moe_detail;', '#include "hx_r4.hpp"\nusing namespace llama_moe_detail;')
    for src,extra in [('src',''),('a',', b')]:
        line=f'data->runtime->process(data->layer, {src}, dst, data->deferred{extra});'
        start=s.index('void llama_moe_slot_runtime::map_custom'+('_lookahead' if extra else '')+'(')
        part=s[start:s.index('\n}',start)]
        if 'epoch' not in part or line not in part:raise ValueError('slot ABI changed')
        s=once(s,line,f'hx_r4::Sample hx_sample({src});\n                '+line+
               '\n                hx_sample.emit(epoch,data->layer,dst,8);')
    # Six HTP slots and two GPU ranks. Read logical IDs from the existing kick input.
    anchor='auto&f=p.hx47_job;'
    s=once(s,anchor,'hx_r4::Sample(dst->src[1]).emit(p.graph_epoch,u.layer,dst,6);\n            '+anchor)
    join='moe_log("HX47 cache epoch='
    s=once(s,join, 'if (hx_r4::trace()) LLAMA_LOG_INFO("HXNS_GPU %llu %d %d %d %d %d %d %d\\n", (unsigned long long)p.graph_epoch,row,ids[row][6],ids[row][7],int(result.plan.slot[0]),int(result.plan.slot[1]),hx47::mode(),int(hx47::capacity));\n                '+join)
    shadow='LLAMA_LOG_INFO("HX45 shadow layer=0 rank=7'
    s=once(s,shadow,'if (hx_r4::trace()) LLAMA_LOG_INFO("HXNS_SHADOW %llu %d %d %d\\n", (unsigned long long)p.graph_epoch,int(row),ids[7],slot);\n                '+shadow)
    return s

def context(s):
    return once(s,'const char * flag40 = std::getenv("HEXORA_TRACE_TOP8");',
                'const char * flag40 = nullptr; // Never split HTP for top-8 inspection.')

def build(root):
    out=[]
    for name,fn in [('llama-graph.cpp',graph),('llama-moe-slot.cpp',slot),('llama-context.cpp',context),('hx_r4.hpp',None)]:
        path='src/'+name
        p=root/path
        if fn is None and p.exists(): raise ValueError('header exists')
        old=p.read_text(encoding='utf-8') if fn else ''
        new=fn(old) if fn else (here/name).read_text(encoding='utf-8')
        out.extend(difflib.unified_diff(old.splitlines(True),new.splitlines(True),'a/'+path if fn else '/dev/null','b/'+path))
    return ''.join(out)
if __name__=='__main__':
    patch=build(Path(sys.argv[1]))
    with open(sys.argv[2],'x',encoding='utf-8',newline='') as f:f.write(patch)
