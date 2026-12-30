"""Optional supplemental patch. python router_cpu.py FORK NEW.diff
Check merged probe log: python router_cpu.py check WIDTH TOKENS LOG [OTHER_LOG ...]
Only reports the actual CPU MUL operand. Never infer HTP weights from CPU results.
"""
import difflib, math, re, sys
from pathlib import Path

PATH='ggml/src/ggml-cpu/ggml-cpu.c'
ANCHOR='                ggml_compute_forward_mul(params, tensor);'
HOOK=r'''                // Worker zero reads the live broadcast operand before this CPU MUL.
                if (params->ith == 0 && !strncmp(tensor->name, "ffn_moe_weighted-", 17)) {
                    const char *enable = getenv("HEXORA_SLOT_ORACLE");
                    const struct ggml_tensor *w = tensor->src[1];
                    if (enable && !strcmp(enable,"1") && w && w->data &&
                        w->type == GGML_TYPE_F32 && w->ne[0] == 1 && w->ne[1] == 8 &&
                        (w->ne[2] == 1 || w->ne[2] == 2) && w->ne[3] == 1) {
                        for (int row = 0; row < w->ne[2]; ++row) {
                            float a[8];
                            for (int k = 0; k < 8; ++k)
                                memcpy(&a[k], (const char *)w->data + row*w->nb[2] + k*w->nb[1], sizeof(float));
                            fprintf(stderr,"HXNS_CPU_W %s %d %.9g %.9g %.9g %.9g %.9g %.9g %.9g %.9g\n",
                                tensor->name+17,row,a[0],a[1],a[2],a[3],a[4],a[5],a[6],a[7]);
                        }
                    }
                }
'''

def patch(root):
    s=(root/PATH).read_text()
    if s.count(ANCHOR)!=1 or 'HXNS_CPU_W' in s:
        raise ValueError('CPU dispatch changed or already instrumented')
    new=s.replace(ANCHOR,HOOK+ANCHOR)
    return ''.join(difflib.unified_diff(s.splitlines(True),new.splitlines(True),'a/'+PATH,'b/'+PATH))

def read(lines,width,total):
    if width not in (1,2) or not 1<=total<=4096:raise ValueError('geometry')
    out={};start=0;seen=0
    for line in lines:
        if 'HX40 READ_A' in line or 'HX40 SHAPE' in line:raise ValueError('HX40')
        n=min(width,total-start)
        if line.startswith('HX4 '):
            i,count,us,rss=map(int,line.split()[1:])
            if (i,count)!=(start,n) or n<=0 or seen!=40*n or min(us,rss)<=0:
                raise ValueError(f'incomplete CPU weights at token {start}: {seen}/{40*n}')
            start+=n
            seen=0
        elif 'HXNS_CPU_W' in line:
            l,r,*values=line.split('HXNS_CPU_W',1)[1].split()
            if not re.fullmatch('[0-9]+',l) or n<=0 or (int(l),int(r))!=divmod(seen,n) or seen>=40*n:
                raise ValueError('weight order')
            a=tuple(map(float,values))
            if len(a)!=8 or not all(math.isfinite(x) and 0<=x<=3.403e38 for x in a) or not any(a):
                raise ValueError('invalid weights')
            out[start+int(r),int(l)]=a
            seen+=1
    if start!=total or seen or len(out)!=40*total:raise ValueError('missing CPU weights')
    return out

if __name__=='__main__':
    if sys.argv[1]=='check':
        _,_,width,total,first,*others=sys.argv
        def load(p):
            with open(p) as f:return read(f,int(width),int(total))
        ref=load(first)
        for path in others:
            actual=load(path)
            for key,a in ref.items():
                if actual[key]!=a:raise ValueError(f'{path} CPU weights differ token/layer {key}')
        print('CPU MUL weights only:',len(ref),'token/layer pairs per log')
    else:
        diff=patch(Path(sys.argv[1]))
        with open(sys.argv[2],'x',newline='') as f:f.write(diff)
