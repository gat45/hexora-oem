"""Compile the inserted block with a strided synthetic CPU operand."""
from router_cpu import HOOK,read
import subprocess,tempfile
from pathlib import Path
src=r'''
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
enum { GGML_TYPE_F32 };
struct ggml_tensor { char name[64]; int type; int ne[4]; size_t nb[4]; void *data; struct ggml_tensor *src[2]; };
int main(void){
    struct {int ith;} worker={0}, *params=&worker;
    float data[32]={0};
    for(int k=0;k<16;k++)data[2*k]=(float)(k+1)/32;
    struct ggml_tensor w={.ne={1,8,2,1},.nb={4,8,64,128},.data=data};
    struct ggml_tensor dst={.src={NULL,&w}}, *tensor=&dst;
    for(int l=0;l<40;l++){
        snprintf(dst.name,sizeof dst.name,"ffn_moe_weighted-%d",l);
        for(worker.ith=0;worker.ith<2;worker.ith++){
''' + HOOK + '}}return 0;}'
with tempfile.TemporaryDirectory() as td:
    exe=Path(td)/'test'
    subprocess.run(['cc','-std=c11','-Wall','-Wextra','-Werror','-x','c','-','-o',exe],input=src,text=True,check=True)
    def run(flag):
        return subprocess.run([exe],env={'HEXORA_SLOT_ORACLE':flag},capture_output=True,check=True,text=True).stderr.splitlines()
    assert not run('0')
    lines=run('1')+['HX4 0 2 10 100']
    assert read(lines,2,2)[1,39][-1]==0.5
    for bad in [lines[1:],lines[::-1],lines[:1]+lines,[lines[0].replace('0.03125','nan')]+lines[1:]]:
        try:read(bad,2,2)
        except ValueError:continue
        raise AssertionError('bad trace accepted')
print('PASS CPU synthetic 40x2, stride, worker, disabled and negative cases')
