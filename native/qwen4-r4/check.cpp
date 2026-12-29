#include "ggml.h"
#include <cassert>
#include <map>
#include <string>
#include <vector>
#define LLAMA_LOG_INFO(...) std::printf(__VA_ARGS__)
#include "hx_r4.hpp"
struct Model { ggml_tensor *output; };
struct Pair { ggml_tensor *a,*b; };
struct Adapter {
    Model *model;
    float alpha;
    std::vector<int> alora_invocation_tokens;
    std::map<std::string,Pair> ab_map;
};
int main(){
    ggml_tensor out{},a{},b{};
    for(auto *t:{&out,&a,&b}){
        t->type=GGML_TYPE_F32;
        t->ne[2]=t->ne[3]=1;
    }
    strcpy(out.name,"output.weight");
    out.ne[0]=a.ne[0]=2048;
    a.ne[1]=b.ne[0]=4;
    b.ne[1]=out.ne[1]=128;
    Model m{&out};
    Adapter l{&m,4,{},{{out.name,{&a,&b}}}};
    std::map<Adapter*,float> adapters{{&l,1}};
    auto ok=[&](){return hx_r4::output_only(&adapters);};
    assert(ok());
    l.ab_map["blk.0.ffn_gate_exps.weight"]={&a,&b};assert(!ok());
    l.ab_map.erase("blk.0.ffn_gate_exps.weight");
    l.alpha=8;assert(!ok());l.alpha=4;
    b.ne[0]=8;assert(!ok());b.ne[0]=4;
    adapters[&l]=0;assert(!ok());adapters[&l]=1;
    auto other=l;adapters[&other]=1;assert(!ok());adapters.erase(&other);
    l.alora_invocation_tokens.push_back(1);assert(!ok());l.alora_invocation_tokens.clear();
    b.ne[1]++;assert(!ok());b.ne[1]--;assert(ok());
    setenv("HEXORA_SLOT_ORACLE","1",1);
    int src[24]={},dst[24]={};
    for(int r=0;r<2;r++)for(int k=0;k<8;k++){src[12*r+k]=8*r+k;dst[12*r+k]=k;}
    a.type=GGML_TYPE_I32;a.ne[0]=8;a.ne[1]=2;a.nb[0]=4;a.nb[1]=48;a.data=src;
    b=a;b.data=dst;
    hx_r4::Sample saved(&a);
    memset(src,0,sizeof(src));
    assert(saved.ids[1][7]==15);
    saved.emit(1,0,&b,8);
    b.ne[0]=6;saved.emit(2,0,&b,6);
    assert(!hx_r4::Sample(&b).rows);
}
