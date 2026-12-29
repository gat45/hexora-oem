from routes import routes,compare
def fixture(w,mode):
    out=['HXNS head-only R4 eligible','HX4 0 %d 123 99'%w]
    for r in range(w):
        for l in range(40):
            six=l==0 and mode!='shadow'
            out.append(f'HXNS 1 {l} {r} {w} {6 if six else 8} 0,1,2,3,4,5,6,7 0,1,2,3,4,5,'+('-1,-1' if six else '6,7'))
        out.append(f'HXNS_GPU 1 {r} 6 7 11 12 '+('2' if mode=='mix62' else '1') if six_mode(mode) else f'HXNS_SHADOW 1 {r} 7 7')
    return out
def six_mode(m):return m!='shadow'
def reject(fn):
    try:fn()
    except ValueError:return
    raise AssertionError('false pass')
for w in (1,2):
    for mode in ('shadow','serial62','mix62'):
        lines=fixture(w,mode)
        run=lambda data:routes(data,w,w,mode,True)[0]
        gold=run(lines)
        assert len(gold)==40*w
        for bad in (lines[:-1],lines+[lines[2]],lines[:2]+lines[-2:],lines+['HX40 READ_A'],lines[:3]+lines[4:]):
            reject(lambda:run(bad))
        changed=lines.copy()
        changed[-2]=changed[-2].replace('0,1,2,3','3,1,2,0',1)
        reject(lambda:compare(gold,run(changed)))
print('PASS 6 synthetic mode/width pairs and 36 negative checks')
