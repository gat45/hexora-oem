"""python test_htp_weights.py FORK — host test, no device and no fork modifications."""
from pathlib import Path
import tempfile,subprocess,sys,os
from htp_overlay import build,PREFIX
from htp_weights import capture

src=r'''
#include <stdint.h>
#include <stddef.h>
#include "htp-ops.h"
#include "hxns-htp.h"
#include <cassert>
int main(int argc,char **){
    const unsigned rows=argc==1?1:2;
    htp_op_desc ops[40]={};
    for(unsigned l=0;l<40;l++){
        ops[l].opcode=l%3?HTP_OP_ADD:HTP_OP_MUL;
        ops[l].params[15]=l%3==1?3:l%3==2?5:0;
        char name[64];
        snprintf(name,sizeof name,"ffn_moe_weighted-%u",l);
        hxns_tag(ops[l],name);
    }
    assert(hxns_bytes(ops,40)==3200);
    htp_op_desc bad={};
    hxns_tag(bad,"ffn_moe_weighted-40"); assert(!hxns_tagged(&bad));
    hxns_tag(bad,"ffn_moe_weighted-2x"); assert(!hxns_tagged(&bad));
    unsigned char wire[3456];
    memset(wire,0xad,sizeof wire);
    uint32_t size=128;
    hxns_send(wire,size,sizeof wire,ops,40,size);
    if(!hxns_enabled()){assert(size==128);return 0;}
    assert(size==3328 && wire[127]==0xad && wire[size]==0xad);
    for(unsigned l=0;l<40;l++){
        float x[32]={};
        for(int j=0;j<16;j++)x[j*2]=(float)(1+j%8)/36;
        htp_tensor w={};
        w.type=HTP_TYPE_F32;w.data=(uintptr_t)x;w.size=sizeof x;
        w.ne[0]=1;w.ne[1]=8;w.ne[2]=rows;w.ne[3]=1;w.nb[1]=8;w.nb[2]=64;
        hxns_record rec={};rec.seq=17;rec.index=l;rec.layer=l;
        assert(hxns_snapshot(&rec,&w));
        memset(x,0,sizeof x); // lifetime ends before response
        memcpy(wire+128+l*sizeof rec,&rec,sizeof rec);
        w.size=55;assert(!hxns_snapshot(&rec,&w));
        w.size=sizeof x;w.data=UINT64_MAX;assert(!hxns_snapshot(&rec,&w));
        w.data=(uintptr_t)x;w.type=HTP_TYPE_F16;assert(!hxns_snapshot(&rec,&w));
    }
    assert(wire[127]==0xad && wire[size]==0xad);
    if(argc==3)hxns_receive(wire,128,size,ops,40,17,HTP_STATUS_MOE_MISS,2u<<16);
    else if(argc==4)hxns_receive(wire,128,size,ops,40,18,HTP_STATUS_OK,0);
    else if(argc==5){size=128;hxns_send(wire,128,129,ops,40,size);assert(size==128);}
    else hxns_receive(wire,128,size,ops,40,17,HTP_STATUS_OK,0);
}'''
root=Path(sys.argv[1]).resolve()
patch=build(root)
assert not any(x.startswith('+') and ('sched_set_eval_callback' in x or 'ggml_build_forward_expand' in x) for x in patch.splitlines())
with tempfile.TemporaryDirectory() as td:
    p=Path(td)
    (p/'h.diff').write_text(patch)
    subprocess.run(['git','apply','--check',p/'h.diff'],cwd=root,check=True)
    flags=['-I',root/PREFIX/'htp','-I',Path(__file__).resolve().parent,'-Wall','-Wextra','-Werror']
    subprocess.run(['cc','-std=c11',*flags,'-x','c','-fsyntax-only','-'],input=src.split('#include <cassert>')[0],text=True,check=True)
    subprocess.run(['g++','-std=c++17',*flags,'-fsanitize=undefined','-fno-sanitize-recover=all','-x','c++','-','-o',p/'t'],input=src,text=True,check=True)
    def run(n,on='1'):
        return subprocess.run([p/'t']+['x']*(n-1),env=dict(os.environ,HEXORA_HTP_WEIGHTS=on),
            capture_output=True,text=True,check=True).stderr.splitlines()
    assert not run(2,'0')
    assert run(3)==run(2)[:4]
    assert run(4)==['HXNS_HTP_ERROR receipt']
    assert run(5)==['HXNS_HTP_ERROR capacity']
    for w in (1,2):
        lines=run(w)
        slots=[f'HXNS 1 {l} {r} {w} 8 0,1,2,3,4,5,6,7 0,1,2,3,4,5,6,7' for l in range(40) for r in range(w)]
        def check(data):return capture(slots+data+[f'HX4 0 {w} 1 1'],w,w)
        vectors=check(lines)
        assert len(vectors)==40*w and len(set(vectors))==1
        for bad in [lines[:-1],lines[1:],lines[::-1],lines+lines[:1],lines+run(4),
                    [lines[0][:-8]+'7fc00000']+lines[1:],[lines[0][:-8]+'bf800000']+lines[1:]]:
            try:check(bad)
            except ValueError:continue
            raise AssertionError('false pass')
print('PASS host HXNS HTP wire 40x1/2, MUL + two fusions, strided, reused, disabled, miss, stale, overflow, invalid')
