"""Apply to a scratch copy. Exercise the actual kick/join with fake GGML, map and GPU."""
import os, shutil, subprocess, sys, tempfile
from pathlib import Path

fixture = r'''
#include "hx47.hpp"
#include <algorithm>
#include <atomic>
#include <cassert>
#include <numeric>
#define LLAMA_LOG_INFO(...) moe_log(__VA_ARGS__)
template<class... T> void moe_log(const char*,T...) {}
using ggml_backend_buffer_t=FILE*;
struct ggml_tensor {
    int64_t ne[4]={8,1,1,1}; size_t nb[2]={4,32};
    void *data=nullptr; FILE *buffer=nullptr; int type=0;
    ggml_tensor *src[3]={};
};
constexpr int GGML_TYPE_Q4_0=0;
bool ggml_is_contiguous(const ggml_tensor*){return true;}
size_t ggml_nbytes(const ggml_tensor*t){return 4*t->ne[0]*t->ne[1]*t->ne[2];}
FILE* ggml_backend_buffer_get_type(FILE*f){return f;}
FILE* ggml_backend_buft_get_device(FILE*f){return f;}
FILE* ggml_backend_dev_backend_reg(FILE*f){return f;}
auto ggml_backend_reg_get_proc_address(FILE*,const char*){return &fileno;}
namespace hx_r4 {
bool trace(){return false;}
struct Sample{explicit Sample(ggml_tensor*){} void emit(uint64_t,int,ggml_tensor*,int){}};
}
std::promise<void> started;
std::thread::id worker;
std::atomic<int> calls{0};
bool fail_gpu=false;
namespace hx47 {
struct Device{};
std::shared_ptr<Device> create(){return std::make_shared<Device>();}
Result calculate(Device&,const Work&w){
    if(pipeline()){
        if(worker==std::thread::id{})worker=std::this_thread::get_id();
        assert(worker==std::this_thread::get_id());
    }
    if(++calls==1)started.set_value();
    if(fail_gpu)throw std::runtime_error("gpu");
    Result r;r.pair={float(w.ids[6]),float(w.ids[7])};return r;
}
}
struct Index{std::vector<bool> materialized;std::vector<uint32_t> checksums;};
struct Manager{int resident_slot(int id){return id;}};
struct State{
    std::mutex mutex;
    struct {unsigned stride=hx47::R;std::string path="fixture";Index*index=nullptr;} dec_tiled;
    bool shared_binding_base=false,slab_released=false;
    int window_width=32;
    std::array<int,256> expert_to_pos{},expert_to_slot{},slot_to_expert{};
    Manager*manager=nullptr;
    bool window_slot_backed(int i){return i>=0;}
    std::array<int,3> dec_pack_order{0,1,2},dec_bind_fams{1,2,3};
    struct Binding{unsigned tiled_bytes=hx47::M;};
    std::array<Binding,3> dec_bindings{};
    State(){std::iota(expert_to_pos.begin(),expert_to_pos.end(),0);
            expert_to_slot=slot_to_expert=expert_to_pos;}
};
struct llama_moe_slot_runtime {
    struct impl{
        struct map_userdata{llama_moe_slot_runtime*runtime;int layer;};
        std::atomic<bool> was_window{false};
        int first_moe_layer=0;
        bool stage2_step_active=false,global_slots=false,direct_buft=false,prefetch_slots=false,
             pf_shared_routes_active=false,error=false;
        struct {bool enabled=false;} lookahead;
        std::mutex resize_mutex;std::recursive_mutex chunk_pool_mutex;
        std::array<State,1> layers;
        bool k8_view_live(size_t){return false;}
        ggml_tensor t;
        std::vector<ggml_tensor*> peers{&t};
        auto k8_peers_live(size_t,int fam){
            t.ne[0]=fam==3?512:2048;t.ne[1]=fam==3?2048:512;t.ne[2]=32;return &peers;
        }
        hx47::BatchFlight hx47_job;
        uint64_t graph_epoch=0;
        bool has_step_error(){return error;}
        void record_step_error(int,const char*){error=true;}
    } state,*pimpl=&state;
    int fault=0;
    static void map_custom(ggml_tensor*d,ggml_tensor*s,int,int,void*raw){
        auto &rt=*static_cast<impl::map_userdata*>(raw)->runtime;
        auto&p=rt.state;
        if(p.was_window)assert(started.get_future().wait_for(std::chrono::seconds(3))==std::future_status::ready);
        p.was_window=true;++p.graph_epoch;
        std::memcpy(d->data,s->data,ggml_nbytes(s));
        if(rt.fault==1)++p.graph_epoch;
        if(rt.fault==2)std::swap(p.layers[0].expert_to_pos[6],p.layers[0].expert_to_pos[7]);
        if(rt.fault==3)p.error=true;
        if(rt.fault==4)static_cast<int*>(d->data)[1]=0;
    }
    // CALLBACKS
};
int main(){
    llama_moe_slot_runtime rt;
    auto&p=rt.state;
    llama_moe_slot_runtime::impl::map_userdata u{&rt,0};
    int ids[16],six[12],slots[12];
    std::iota(ids,ids+16,0);
    for(int i=0;i<12;i++)six[i]=8*(i/6)+i%6;
    float x[4096]={},htp[12],out[16];
    std::copy(six,six+12,htp);
    p.t.buffer=tmpfile();assert(p.t.buffer);p.t.data=x;
    ggml_tensor logical,raw,act,k,h,j;
    logical.data=ids;raw.data=six;act.data=x;act.ne[0]=2048;
    raw.ne[0]=k.ne[0]=6;k.nb[1]=raw.nb[1]=24;
    k.data=slots;k.src[0]=&raw;k.src[1]=&logical;k.src[2]=&act;
    h.data=htp;j.data=out;j.ne[0]=1;j.ne[1]=8;j.src[0]=&h;j.src[1]=&logical;
    for(int i=0;i<100;i++){
        int n=1+i%2;
        raw.ne[1]=logical.ne[1]=act.ne[1]=k.ne[1]=j.ne[2]=n;
        calls=0;started=std::promise<void>();p.error=false;
        rt.fault=hx47::pipeline()&&i>=90&&i<=93?i-89:0;
        fail_gpu=i==94;
        if(!hx47::pipeline()){++p.graph_epoch;p.was_window=true;}
        rt.kick(&k,&u);
        if(hx47::mode()==1)assert(calls==0);
        if(rt.fault){
            assert(p.error&&!p.hx47_job.pending.valid());
            for(int a=0;a<6*n;a++)assert(slots[a]==-1);
            if(rt.fault==2)std::swap(p.layers[0].expert_to_pos[6],p.layers[0].expert_to_pos[7]);
            continue;
        }
        assert(!p.error);
        if(i==95)std::swap(ids[6],ids[7]);
        if(i==96)++p.graph_epoch;
        rt.collect(&j,&u);
        if(i==95)std::swap(ids[6],ids[7]);
        assert(!p.hx47_job.pending.valid());
        if(i>=94&&i<=96){assert(p.error);continue;}
        assert(!p.error&&calls==n);
        for(int a=0;a<8*n;a++)assert(out[a]==float(ids[a]));
    }
    fclose(p.t.buffer);
}
'''
with tempfile.TemporaryDirectory() as temp:
    root=Path(temp)
    (root/'src').mkdir()
    for name in ('hx47.hpp','hx45.cpp','llama-moe-slot.cpp'):
        shutil.copyfile(Path(sys.argv[1])/'src'/name,root/'src'/name)
    patch=Path(__file__).resolve().with_name('hx47_overlap.patch')
    for flags in (['--check'],[]):
        subprocess.run(['git','apply',*flags,patch],cwd=root,check=True)
    s=(root/'src/llama-moe-slot.cpp').read_text()
    helper=s[s.index('static hx47::IDs hx47_read_ids'):s.index('ggml_tensor * llama_moe_slot_runtime::hx47_launch')]
    callbacks=''
    for method,tag in [('kick','::hx47_launch('),('collect','::hx47_collect(')]:
        a=s.index('auto op=[]',s.index(tag))
        b=s.index('    return ggml_custom_4d',a)
        callbacks+='void '+method+'(ggml_tensor*dst,void*raw){'+s[a:b]+'op(dst,0,1,raw);}\n'
    (root/'test.cpp').write_text(fixture.replace('// CALLBACKS',helper+callbacks))
    for cap in (2,32):
        subprocess.run([os.environ.get('CXX','g++'),'-std=c++17','-pthread','-Wall','-Wextra','-Werror',
                        '-fsanitize=undefined','-fno-sanitize-recover=all','-Isrc',f'-DHX47_CACHE_SLOTS={cap}',
                        'test.cpp','-o','test'],cwd=root,check=True)
        for mode,flag in [('serial62','1'),('mix62','0'),('mix62','1')]:
            subprocess.run([root/'test'],cwd=root,timeout=20,check=True,env=dict(os.environ,
                           HEXORA_OPENCL='1',HEXORA_HX45=mode,HEXORA_HX47_PIPELINE=flag))
print('PASS HX47 callbacks, 2/32 slots, serial/async/pipeline, rows 1/2, injected faults, mock GPU/map')

from overlap import summarize
kick='HX47 kick epoch=1 early=1 begin_us=1 post_us=2 map_begin_us=3 map_end_us=10 htp_window_start_us=12'
join='HX47 joined epoch=1 rows=2 htp_window_end_us=20 wait_us=8 '
a=join+'row=0 worker_us=4 submit_us=9 complete_us=14'
b=join+'row=1 worker_us=15 submit_us=17 complete_us=27'
assert summarize([kick,a,b])==dict(epochs=1,rows=2,early=1,
    median_us=dict(wait=8,kick=11,job_map=6,job_window=7,submit_window=5))
for log in ([],[kick,a],[kick,b,a],[kick,a,a],[kick,a,b.replace('15','13')],
            [kick,a,b.replace('wait_us=8','wait_us=9')],[kick,a,b,kick,a,b]):
    try:
        summarize(log)
    except ValueError:
        continue
    raise AssertionError(log)
print('PASS host intervals and invalid trace rejection')
