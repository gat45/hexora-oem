"""HX53 paired cold-process C1 vs C1+staging. Never publish unverified timings."""
import argparse
import contextlib
import json
from pathlib import Path
import re
import statistics
import sys
from types import SimpleNamespace

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/'hx51'))
import hx51 as host
from hx51 import hx, need


def intervals_overlap(a,b,intervals):
    total=0
    for c,d in intervals:
        lo=max(a,c); hi=min(b,d)
        if hi>lo: total+=hi-lo
    return total

def events(text, lookups, htp_intervals=None):
    jobs={}
    for line in text.splitlines():
        code,e,l,x,start,end,size=line.split()
        e,l,x,start,end,size=map(int,(e,l,x,start,end,size))
        key=e,l,x
        need(code in ('Q','R','D','H','E') and 1<=l<40 and 0<=x<256
             and 0<=start<=end and size>=0,'bad stage record')
        job=jobs.setdefault(key,{})
        need(code not in job and (code=='Q' or 'Q' in job), f'bad event order {key}')
        job[code]=start,end,size
    need(jobs,'no HX53 offers on this input')
    stats=dict(offers=len(jobs),hits=0,read_bytes=0,used_bytes=0,errors=0,
               before_demand_ns=0,read_ns=0,copy_ns=0,late=0,missing_demand=0,
               overlap_ns=None if htp_intervals is None else 0, overlap_proven=htp_intervals is not None)
    for (e,l,x),j in jobs.items():
        q,_,size=j['Q']
        need(('R' in j)!=('E' in j),'missing or multiple completions')
        a,b,count=j.get('R',j.get('E'))
        need(q<=a and count<=size and (count==size or 'E' in j),'bad read')
        stats['read_bytes']+=count
        stats['read_ns']+=b-a
        stats['errors']+=int('E' in j)
        if 'D' in j:
            d=j['D'][0]
            need(d>=q,'bad demand timestamp')
            stats['before_demand_ns']+=max(0,min(d,b)-a)
            if htp_intervals is not None:
                # Only overlap with real HTP execution intervals is evidence;
                # read time before demand alone is NOT HTP overlap.
                stats['overlap_ns']+=intervals_overlap(a,b,htp_intervals.get((e,l),()))
            stats['late']+=int(b>d)
        else:
            stats['missing_demand']+=1
        if 'H' in j:
            begin,end,used=j['H']
            need('D' in j and 'R' in j and max(j['D'][0],b)<=begin and used==size
                 and x in lookups.get((e,l),()),f'unproven demand hit {(e,l,x)}')
            stats['hits']+=1
            stats['used_bytes']+=used
            stats['copy_ns']+=end-begin
    stats['unused_bytes']=stats['read_bytes']-stats['used_bytes']
    return stats


def verify(dest,pi,case,enabled,clean):
    base=dest/f'p{pi}'
    resp=json.loads(base.with_suffix('.json').read_bytes())
    valid=hx.validate_tokens(resp,32)
    need(resp['prompt']==hx.PROMPTS[pi],'wrong prompt')
    native=(dest/'qwen.log').read_text(encoding='utf-8')
    hx.active(case,native)
    flags=set(re.findall(r'HX53 enabled=(\d+) mode=(\d+)',native))
    need(flags=={(str(int(enabled)),'0')},'HX53 or native read mode not confirmed')
    requested=json.loads((dest/'requested.json').read_bytes())
    need('LLAMA_MOE_PREFILL_PROTECT_DECODE=0' in requested and
         'LLAMA_MOE_MERGE_READS=0' in requested and
         'LLAMA_MOE_VERIFY_CRC=1' in requested and
         'LLAMA_MOE_VERIFY_CRC_ONCE=0' in requested and
         all(f'{k}={v}' in requested for k,v in host.ENV[0].items()),'incompatible runtime')
    need(clean==('HEXORA_WARM_PROFILE=1' not in requested),'wrong probe configuration')
    data=dict(tps=valid['validated_tps'],predicted_ms=valid['timings']['predicted_ms'],
              prompt_ms=valid['timings']['prompt_ms'],draft_accepted=valid['timings']['draft_n_accepted'])
    host.evidence(0,native,'')
    if not clean:
        profile,_=host.read_profile(base,True)
        independent=host.Replay()
        independent.prompt(base,case)
        independent.check(host.VERIFIER)
        data['misses']=sum(l['miss'] for l in profile['audit']['layers'])
        data['backed_chunks']=statistics.mean(profile['audit']['chunks_per_pass'])
        data['demand_ns_by_layer']=[sum(p[i] for p in profile['demand_ns']) for i in range(40)]
        if enabled:
            ls=hx.parse_lookup(base.with_suffix('.txt').read_text())
            misses={(l['epoch'],l['layer']):l['miss_ids'] for l in ls if l['window']}
            data['stage']=events((dest/'hx53.trace').read_text(),misses)
            need(data['stage']['errors']==0,'speculative read error')
    return host.identity(resp),data


def capture(args,dest,pi,case,enabled,clean):
    before=host.sensors(args)
    need(0<=before[0]<3 and before[1]>=786432,'device guard')
    env=dict(host.ENV[0], LLAMA_MOE_MERGE_READS='0',LLAMA_MOE_PREFETCH_MAX_ROWS='8',
             LLAMA_MOE_VERIFY_CRC='1',LLAMA_MOE_VERIFY_CRC_ONCE='0')
    with contextlib.redirect_stdout(sys.stderr):
        hx.cmd_capture(SimpleNamespace(adb=args.adb,serial=args.serial,token_file=args.token_file,
            case=case,profile=case.lower(),n_predict=32,persistent=False,prompts=str(pi),
            out=dest,env=[f'{k}={v}' for k,v in env.items()],hx53=enabled,hx53_clean=clean))
    after=host.sensors(args)
    (dest/'sensors.json').write_text(json.dumps([before,after]))


def paired(a,b):
    need(a['tps']>0 and b['tps']>0,'nonpositive rate')
    return dict(control=a['tps'],stage=b['tps'],delta=b['tps']-a['tps'],
                percent=100*(b['tps']/a['tps']-1))


def experiment(args):
    if args.cmd=='device':
        need(host.VERIFIER.is_file(),'build Blood verifier')
        args.out.mkdir(exist_ok=False,parents=True)
    results=[]
    for pi in args.prompts:
        ref=None
        def trial(tag,case='C1',enabled=False,clean=False):
            nonlocal ref
            dest=args.out/f'p{pi}-{tag}'
            if args.cmd=='device':
                capture(args,dest,pi,case,enabled,clean)
            identity,info=verify(dest,pi,case,enabled,clean)
            if ref is None:
                ref=identity
            if identity!=ref:
                first=next((k for k,(a,b) in enumerate(zip(ref[2],identity[2])) if a!=b),None)
                raise ValueError(f'BLOCKED {dest.name} first token difference={first}')
            sensors=json.loads((dest/'sensors.json').read_text())
            need(len(sensors)==2 and all(0<=t<3 and m>=786432 for t,m in sensors),'device drift')
            return dict(info,sensors=sensors)
        trial('reference','C0')
        trial('repeat','C0')
        profiled=[]
        for clean in (False,True):
            for rep in range(args.repeats):
                pair={}
                for on in ([False,True] if rep%2==0 else [True,False]):
                    tag=f'{"clean" if clean else "profile"}-{rep}-{"B" if on else "A"}'
                    pair[on]=trial(tag,enabled=on,clean=clean)
                a,b=pair[False],pair[True]
                thermal={t for record in (a,b) for t,m in record['sensors']}
                comparable=len(thermal)==1
                if not clean:
                    comparable &= abs(a['backed_chunks']-b['backed_chunks'])<=2
                    profiled.append(b['stage']['hits'])
                row=dict(prompt=pi,repeat=rep,clean=clean,comparable=comparable,
                         A=a,B=b,**paired(a,b))
                results.append(row)
                print(json.dumps(row),flush=True)
            if not clean:
                need(sum(profiled)>0,'inconclusive: no demand served by HX53')
    for clean in (False,True):
        pairs=[r for r in results if r['clean']==clean and r['comparable']]
        need(pairs,'no comparable pairs')
        print(json.dumps(dict(clean=clean,pairs=len(pairs),
            median_delta_tps=statistics.median(r['delta'] for r in pairs),
            median_gain_pct=statistics.median(r['percent'] for r in pairs))))


if __name__=='__main__':
    cli=argparse.ArgumentParser()
    sub=cli.add_subparsers(dest='cmd',required=True)
    for cmd in ('device','replay'):
        p=sub.add_parser(cmd)
        p.add_argument('--out',type=Path,required=True)
        p.add_argument('--prompts',type=int,nargs='+',choices=range(10),default=[4])
        p.add_argument('--repeats',type=int,default=2)
        if cmd=='device':
            p.add_argument('--serial',required=True)
            p.add_argument('--token-file',required=True)
            p.add_argument('--adb',default='adb')
    args=cli.parse_args()
    need(args.prompts[0]==4 and len(set(args.prompts))==len(args.prompts) and
         args.repeats>0 and args.repeats%2==0,'P4 first and balanced repetitions required')
    experiment(args)
