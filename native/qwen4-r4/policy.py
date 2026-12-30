"""Generate changes for the active OEM fork. All new policies require explicit selection."""
CPP='Android-App/MobiInfer-Android/app/src/main/cpp/'
WINDOW=r'''inline std::string scaled_qwen4_layer_windows(int total_slots, int n_layers = 40) {
    if (n_layers != 40 || total_slots < 320 || total_slots > 10240) return {};
    int w[40], demand[40];
    for(int i=0;i<40;i++){w[i]=8;demand[i]=1;}
    // Optional measured misses, in layer order. Uniform if no calibration exists.
    const char *s = std::getenv("HEXORA_Q40_DEMAND");
    if (s && *s) for(int i=0;i<40;i++){
        if (*s<'0' || *s>'9') return {};
        char *end=nullptr;
        long n=std::strtol(s,&end,10);
        if(n<0 || n>1000000 || *end!=(i==39?'\0':','))return {};
        demand[i]=int(n)+1;
        s=end+1;
    }
    // Allocate each remaining slot by decreasing marginal demand, deterministic ties.
    for(int n=320;n<total_slots;n++){
        int best=-1;
        for(int i=0;i<40;i++) if(w[i]<256 &&
           (best<0 || demand[i]*w[best]>demand[best]*w[i])) best=i;
        if(best<0)return {};
        ++w[best];
    }
    std::string out;
    for(int i=0;i<40;i++){
        if(i)out+=',';
        out+=std::to_string(i)+":"+std::to_string(w[i]);
    }
    return out;
}'''

def config(s):
    start=s.index('inline std::string scaled_qwen4_layer_windows(')
    end=s.index('\n}',start)+2
    prior=s[start:end].replace('scaled_qwen4_layer_windows','original_qwen4_layer_windows',1)
    guard='''    if (!std::getenv("HEXORA_Q40_DEMAND"))
        return original_qwen4_layer_windows(total_slots,n_layers);
'''
    return '#include <cstdlib>\n'+s[:start]+prior+'\n'+WINDOW.replace('    if (n_layers',guard+'    if (n_layers')+s[end:]

def runtime(s):
    from overlay import once
    # Keep baseline policies unless a diagnostic arm is explicitly requested.
    # A previous calibration may veto a GPU run. Decide before any pool is created.
    s=once(s,'const std::string hx45_mode = hx45_value ? hx45_value : "";',
           '''std::string hx45_mode = hx45_value ? hx45_value : "";
    const char *veto=std::getenv("HEXORA_Q40_GPU_VETO");
    if (qwen4 && veto && std::string(veto)=="1" &&
        (hx45_mode=="mix62" || hx45_mode=="serial62")) {
        if (!env.set("HEXORA_HX45","off")) throw std::runtime_error("HX47 veto");
        hx45_mode="off";
        LOGi("HX47 veto before pool planning, keep native lookahead");
    }''')
    s=once(s,'cfg_hc_group_norm = mobiinfer::default_hc_group_norm(dft_in);',
           '''cfg_hc_group_norm = mobiinfer::default_hc_group_norm(dft_in);
                if (qwen4 && is_q4_0_layer) {
                    const char *hc=std::getenv("HEXORA_Q40_HC");
                    if (hc && (std::string(hc)=="1" || std::string(hc)=="2")) cfg_hc_group_norm=*hc-'0';
                }''')
    s=once(s,'// Resolve speculative type and draft_n_max',
           '''if (is_q4_0_layer && cfg_draft_n_max<=0) {
        const char *n=std::getenv("HEXORA_Q40_NMAX");
        if(n && (std::string(n)=="3" || std::string(n)=="6"))cfg_draft_n_max=*n-'0';
    }
    // Resolve speculative type and draft_n_max''')
    return s

def cache(s):
    from overlay import once
    s=once(s,'std::array<Entry,capacity> cells{};', '''std::array<Entry,capacity> cells{};
    std::array<unsigned,256> frequency{};''')
    s=once(s,'Plan reserve(const Work&w) {','''Plan reserve(const Work&w) {
        const auto *flag=std::getenv("HEXORA_HX47_FREQ");
        const bool freq=flag && std::strcmp(flag,"1")==0;
        if(freq){
            if((tick%256)==0)for(auto &v:frequency)v/=2;
            for(int i=0;i<2;++i){
                require(w.pos[i]>=0 && w.pos[i]<256,"bad position");
                ++frequency[w.pos[i]];
            }
        }''')
    return once(s,'if(victim==capacity||cells[j].age<cells[victim].age)victim=j;',
        '''if(victim==capacity){victim=j;continue;}
                const auto f1=freq?frequency.at(cells[j].pos):0u;
                const auto f2=freq?frequency.at(cells[victim].pos):0u;
                if(f1<f2 || (f1==f2 && cells[j].age<cells[victim].age)) victim=j;''')

if __name__=='__main__':
    import sys,difflib
    from pathlib import Path
    root=Path(sys.argv[1])
    out=[]
    for path,fn in [(CPP+'moe_config.h',config),(CPP+'moe_runtime.cpp',runtime),('src/hx47.hpp',cache)]:
        old=(root/path).read_text()
        if 'HEXORA_Q40_' in old or 'HEXORA_HX47_FREQ' in old:raise ValueError('already patched')
        out.extend(difflib.unified_diff(old.splitlines(True),fn(old).splitlines(True),'a/'+path,'b/'+path))
    with open(sys.argv[2],'x',newline='') as f:f.writelines(out)
