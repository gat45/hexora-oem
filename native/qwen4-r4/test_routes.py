from routes import routes,compare
def fixture(w,mode):
    out=['HXNS head-only R4 eligible','HX4 0 %d 123 99'%w]
    for l in range(40):
        for r in range(w):
            six=l==0 and mode!='shadow'
            slots='0,1,2,3,4,5,'+('-1,-1' if six else '6,7')
            out.append(f'HXNS 1 {l} {r} {w} {6 if six else 8} 0,1,2,3,4,5,6,7 {slots}')
            if l==0:
                if mode=='shadow':
                    out.append(f'HXNS_SHADOW 1 {r} 7 7')
                    out.append('I HX45 shadow layer=0 rank=7 row=%d id=7 slot=7 max_abs=0.002 rel_l2=0.011 weight_write_bytes=0'%r)
                else:
                    out.append(f'HXNS_GPU 1 {r} 6 7 11 12 '+('2' if mode=='mix62' else '1')+' 32')
    return out
def six_mode(m):return m!='shadow'
def reject(fn):
    try:fn()
    except ValueError:return
    raise AssertionError('false pass')
for w in (1,2):
    for mode in ('shadow','serial62','mix62'):
        lines=fixture(w,mode)
        run=lambda data:routes(data,w,w,mode,True,slots_capacity=32)[0]
        gold=run(lines)
        assert len(gold)==40*w
        for bad in (lines[:-1],lines+[lines[2]],lines[:2]+lines[-2:],lines+['HX40 READ_A'],lines[:3]+lines[4:]):
            reject(lambda:run(bad))
        changed=lines.copy()
        changed[-2]=changed[-2].replace('0,1,2,3','3,1,2,0',1)
        reject(lambda:compare(gold,run(changed)))
        # Audit adversarial injections.
        htp=lines.copy()
        for i,x in enumerate(htp):
            if x.startswith('HXNS 1 0 0 '):htp[i]=x.replace(' 0,1,2,3,4,5',' 99999,1,2,3,4,5',1);break
        reject(lambda:run(htp))
        if mode!='shadow':
            gpu=lines.copy()
            for i,x in enumerate(gpu):
                if x.startswith('HXNS_GPU '):
                    p=x.split();p[5]='777';p[6]='888';gpu[i]=' '.join(p);break
            reject(lambda:run(gpu))
        if mode=='shadow':
            run([x.replace("max_abs=0.002","max_abs=0.05") for x in lines])
            for field in ("max_abs=0.051","max_abs=nan","max_abs=-0.001"):
                reject(lambda:run([x.replace("max_abs=0.002",field) for x in lines]))
            reject(lambda:run([x.replace("weight_write_bytes=0","weight_write_bytes=0.1") for x in lines]))
            shadow=lines.copy()
            for i,x in enumerate(shadow):
                if 'HX45 shadow ' in x:shadow[i]=x.replace('rel_l2=0.011','rel_l2=800');break
            reject(lambda:run(shadow))
            noshadow=[x for x in lines if 'HX45 shadow ' not in x]
            reject(lambda:run(noshadow))
        jumped=lines.copy()
        for i,x in enumerate(jumped):
            if x.startswith('HXNS 1 '):jumped[i]=x.replace('HXNS 1 ','HXNS 900 ',1)
        reject(lambda:run(jumped))
        reversed_lines=lines.copy()
        idx=[i for i,x in enumerate(reversed_lines) if x.startswith('HXNS 1 ')]
        first,second=idx[0],idx[-1] if len(idx)==1 else idx[1]
        reversed_lines[first],reversed_lines[second]=reversed_lines[second],reversed_lines[first]
        reject(lambda:run(reversed_lines))
print('PASS 6 synthetic mode/width pairs and negative checks incl audit injections')

