#ifndef HXNS_HTP_H
#define HXNS_HTP_H
#include <stdint.h>
#include <string.h>

// Shared host/DSP wire extension, appended AFTER the existing profiler/trace area.
// Never alias a tensor, cached op params, or profiler data. One record per tagged op.
struct hxns_record {
    uint64_t seq;
    uint32_t index;
    uint16_t layer, rows;
    uint32_t bits[16];
};
HTP_OPBUF_STATIC_ASSERT(sizeof(struct hxns_record)==80, "HXNS record ABI");

static inline int hxns_tagged(const struct htp_op_desc *op) {
    return op->pad[0]==0x4858 && op->pad[1]<40 &&
        (op->opcode==HTP_OP_MUL || (op->opcode==HTP_OP_ADD &&
        (op->params[15]==3 || op->params[15]==5)));
}
static inline size_t hxns_bytes(const struct htp_op_desc *ops, uint32_t n) {
    size_t count=0;
    for(uint32_t i=0;i<n;++i) if(hxns_tagged(ops+i)) ++count;
    return count<=40 ? count*sizeof(struct hxns_record) : 0;
}
static inline int hxns_snapshot(struct hxns_record *rec, const struct htp_tensor *w) {
    if(!w || !w->data || w->type!=HTP_TYPE_F32 || w->ne[0]!=1 || w->ne[1]!=8 ||
       (w->ne[2]!=1 && w->ne[2]!=2) || w->ne[3]!=1 || w->nb[1]<4 ||
       (w->flags & HTP_TENSOR_TILED)) return 0;
    const uint64_t span=7ull*w->nb[1]+4;
    const uint64_t bytes=span+(uint64_t)(w->ne[2]-1)*w->nb[2];
    if((w->ne[2]>1 && w->nb[2]<span) || bytes>w->size ||
       w->data>UINTPTR_MAX-(bytes-1)) return 0; // no truncation of extended DSP addresses
    for(uint32_t r=0;r<w->ne[2];++r)
        for(uint32_t k=0;k<8;++k)
            memcpy(&rec->bits[r*8+k],(const uint8_t *)(uintptr_t)w->data+r*w->nb[2]+k*w->nb[1],4);
    rec->rows=(uint16_t)w->ne[2];
    return 1;
}
#ifdef __cplusplus
#include <cstdlib>
#include <cstdio>
static inline bool hxns_enabled() {
    static const bool enabled=[](){
        const char *s=std::getenv("HEXORA_HTP_WEIGHTS");
        return s && !strcmp(s,"1");
    }();
    return enabled;
}
static inline void hxns_tag(htp_op_desc &op, const char *name) {
    op.pad[0]=op.pad[1]=0;
    if(!name || strncmp(name,"ffn_moe_weighted-",17)) return;
    const char *p=name+17;
    if(*p<'0'||*p>'9') return;
    unsigned l=*p++-'0';
    if(*p>='0'&&*p<='9') l=l*10+(*p++-'0');
    if(*p || l>=40) return;
    op.pad[0]=0x4858;
    op.pad[1]=(uint16_t)l;
}
template<class Size> static inline void hxns_send(void *ptr,size_t used,size_t limit,const htp_op_desc *ops,
                             uint32_t n,Size &size) {
    if(!hxns_enabled()) return;
    const size_t extra=hxns_bytes(ops,n);
    if(!extra) return;
    if(used>limit || extra>limit-used || used>UINT32_MAX-extra) {
        fprintf(stderr,"HXNS_HTP_ERROR capacity\n");
        return;
    }
    memset((uint8_t*)ptr+used,0,extra);
    size=(uint32_t)(used+extra);
}
static inline void hxns_receive(const void *ptr,size_t used,size_t size,const htp_op_desc *ops,
                                uint32_t n,uint64_t seq,uint32_t status,uint32_t miss) {
    if(!hxns_enabled() || size==used) return;
    if(size<used || size-used!=hxns_bytes(ops,n) ||
       (status!=HTP_STATUS_OK && status!=HTP_STATUS_MOE_MISS)) {
        fprintf(stderr,"HXNS_HTP_ERROR response\n"); return;
    }
    for(uint32_t i=0;i<n;++i) {
        if(status==HTP_STATUS_MOE_MISS && i>=(miss>>16)) break;
        if(!hxns_tagged(ops+i)) continue;
        hxns_record rec;
        memcpy(&rec,(const uint8_t*)ptr+used,sizeof(rec));
        used+=sizeof(rec);
        if(rec.seq!=seq || rec.index!=i || rec.layer!=ops[i].pad[1] ||
           !rec.rows || rec.rows>2) {
            fprintf(stderr,"HXNS_HTP_ERROR receipt\n"); return;
        }
        for(unsigned r=0;r<rec.rows;r++) {
            const uint32_t *a=rec.bits+8*r;
            fprintf(stderr,"HXNS_HTP_W %llu %u %u %u %08x %08x %08x %08x %08x %08x %08x %08x\n",
                (unsigned long long)seq,i,(unsigned)rec.layer,r,a[0],a[1],a[2],a[3],a[4],a[5],a[6],a[7]);
        }
    }
}
#endif
#endif
