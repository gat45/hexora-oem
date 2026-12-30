#pragma once
#include <cstdlib>
#include <cstring>
#include <cstdint>
#include <cstdio>

namespace hx_r4 {
// Inspect the live adapter map, never infer eligibility from a filename or environment.
template<class Map> bool output_only(const Map * map) {
    if (!map || map->size()!=1) return false;
    const auto & e=*map->begin();
    const auto * a=e.first;
    if (!a || e.second!=1.f || a->alpha!=4.f || !a->alora_invocation_tokens.empty() ||
        a->ab_map.size()!=1 || !a->model || !a->model->output) return false;
    auto * out=a->model->output;
    if (std::strcmp(out->name,"output.weight") || out->ne[0]!=2048 ||
        out->ne[1]<2 || out->ne[1]>1000000 || out->ne[2]!=1 || out->ne[3]!=1) return false;
    const auto & item=*a->ab_map.begin();
    if (item.first!="output.weight") return false;
    const auto * x=item.second.a;
    const auto * y=item.second.b;
    return x && y && x->type==GGML_TYPE_F32 && y->type==GGML_TYPE_F32 &&
        x->ne[0]==2048 && x->ne[1]==4 && y->ne[0]==4 && y->ne[1]==out->ne[1] &&
        x->ne[2]==1 && x->ne[3]==1 && y->ne[2]==1 && y->ne[3]==1;
}

// Only borrowed CPU operands of an already executing slot map. No tensor retained.
inline bool trace(){
    const char * flag=std::getenv("HEXORA_SLOT_ORACLE");
    return flag && !std::strcmp(flag,"1");
}
struct Sample {
    int ids[2][8]{};
    int rows=0;
    explicit Sample(const ggml_tensor * t) noexcept {
        if (!trace() || !valid(t,8)) return;
        rows=int(t->ne[1]);
        for(int r=0;r<rows;r++) copy(t,r,ids[r],8);
    }
    static bool valid(const ggml_tensor *t,int width) {
        return t && t->data && t->type==GGML_TYPE_I32 && t->ne[0]==width &&
            (t->ne[1]==1 || t->ne[1]==2) && t->ne[2]==1 && t->ne[3]==1 &&
            t->nb[0]==4 && t->nb[1]>=size_t(width)*4;
    }
    static void copy(const ggml_tensor *t,int r,int *out,int n) {
        static_assert(sizeof(int)==4,"int32");
        std::memcpy(out,static_cast<const char*>(t->data)+r*t->nb[1],4*n);
    }
    void emit(uint64_t epoch,int layer,const ggml_tensor *dst,int count,int capacity) const {
        if (!rows || (count!=6 && count!=8) || !valid(dst,count) || dst->ne[1]!=rows) return;
        for(int r=0;r<rows;r++) {
            int s[8]={0,0,0,0,0,0,-1,-1};
            copy(dst,r,s,count);
            auto & x=ids[r];
            LLAMA_LOG_INFO("HXNS %llu %d %d %d %d %d %d,%d,%d,%d,%d,%d,%d,%d %d,%d,%d,%d,%d,%d,%d,%d\n",
                (unsigned long long)epoch,layer,r,rows,count,capacity,
                x[0],x[1],x[2],x[3],x[4],x[5],x[6],x[7],
                s[0],s[1],s[2],s[3],s[4],s[5],s[6],s[7]);
        }
    }
};
}
