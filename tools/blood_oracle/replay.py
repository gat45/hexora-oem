"""Lossless numeric adapter for the Blood verifier. No cache_oracle imports."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import os


def need(ok, msg):
    if not ok:
        raise ValueError(msg)


def fields(line):
    pairs = [p.split('=', 1) for p in line.split()[1:]]
    d = dict(pairs)
    need(len(pairs) == len(d), 'duplicate field')
    return d


def limbs(s):
    need(re.fullmatch('[a-fA-F0-9]{64}', s), 'invalid 256-bit mask')
    return [int(s[i:i+8], 16) for i in range(56, -1, -8)]


def put(table, key, value):
    need(key not in table, f'duplicate event {key}')
    table[key] = value


class Replay:
    def __init__(self):
        self.rows = []
        self.labels = []
        self.binding = {}
        self.count = -1
        self.last_epoch = None

    def emit(self, label, *row):
        for i, n in enumerate(row):
            low = -1 if row[0] == 3 and i in (3, 4, 5) else 0
            need(type(n) is int and low <= n <= 0xffffffff, f'{label} invalid number {n}')
        self.labels.append(label)
        self.rows.append(' '.join(map(str, row))+'\n')

    def check(self, exe):
        cmd = str(exe.resolve())
        if os.name == 'nt':
            import re as _re
            if _re.match(r'^[A-Za-z]:\\', cmd):
                cmd = '/mnt/' + cmd[0].lower() + '/' + cmd[3:].replace('\\', '/')
            runcmd = ['wsl.exe', '--', cmd]
        else:
            runcmd = [cmd]
        if os.name == 'nt':
            proc = subprocess.run(runcmd, input=''.join(self.rows).encode('ascii'),
                                  capture_output=True, timeout=120, check=True)
            stdout = proc.stdout.decode('ascii', 'replace')
        else:
            proc = subprocess.run(runcmd, input=''.join(self.rows),
                                  text=True, capture_output=True, timeout=120, check=True)
            stdout = proc.stdout
        for line in stdout.splitlines():
            if line.startswith('REVIEW '):
                raise ValueError('Replay credit evidence required for '+self.labels[int(line.split()[1])-1])
            if line.startswith('FAIL '):
                raise ValueError('Blood rejected '+self.labels[int(line.split()[1])-1])
        need(stdout.strip() == f'DONE {len(self.rows)}', 'incomplete Blood verdict')

    def pager(self, path):
        ops = evictions = 0
        for line in path.read_text().splitlines():
            need(line.startswith('P '), 'bad pager row')
            d = fields(line)
            if d['kind'] not in ('op', 'evict'):
                need(d['kind'] in ('decide', 'transfer', 'offer'), 'unknown pager kind')
                continue
            key = int(d['layer']), int(d['chunk'])
            label = f'{path.name} {key} {d["op"]}'
            if d['kind'] == 'evict':
                self.emit(label, 5, *key, int(d['evicted_experts']), int(d['bytes']))
                evictions += 1
                continue
            delta = {'alloc':1, 'alloc_next':1, 'free':-1}[d['op']]
            count = int(d['resident'])
            self.emit(label, 3, *key, delta, self.binding.get(key, -1),
                      self.count, count, int(d['budget']))
            self.binding[key] = int(delta == 1)
            self.count = count
            ops += 1
        return ops, evictions

    def protection(self, path, case):
        layers, exposed = set(), set()
        for line in path.read_text(errors='replace').splitlines():
            if 'decode-protection:' not in line:
                continue
            d = fields('C '+line.split('decode-protection:', 1)[1])
            need(case in ('C3','C4','C5','C6') and d['path']=='shared', 'unexpected protection')
            values = [int(d[k]) for k in ('enabled','layer','eligible','hits','free_fills','delta','replace')]
            on, layer, eligible, _, _, delta, replace = values
            need(all(v in (0,1) for v in (on,eligible,replace)), 'invalid protection flag')
            self.emit(f'{case} protection L{layer}', 4, int(case=='C6'), *values)
            layers.add(layer)
            if eligible and delta:
                exposed.add(layer)
        need(layers or case not in ('C3','C4','C5','C6'), 'missing shared evidence')
        return sorted(layers), sorted(exposed)

    def prompt(self, base, case=None):
        rt, lookup, snap, hx = {}, {}, {}, {}
        for line in base.with_suffix('.txt').read_text().splitlines():
            p = line.split()
            key = int(p[1]), int(p[2])
            need(0 <= key[1] < 40, 'invalid layer')
            if p[0]=='RT2':
                need(int(p[3]) > 0 and int(p[4]) == 8 and p[5] in ('0','1')
                     and len(p)==7+8*int(p[3]), f'bad RT2 {key}')
                put(rt, key, p)
            elif p[0]=='L':
                need(len(p)==14 and p[5] in ('0','1'), 'bad L')
                if p[5]=='1':
                    put(lookup, key, p)
            elif p[0]=='S':
                need(len(p)==13 and p[5] in ('0','1'), 'bad S')
                if p[5]=='1':
                    put(snap, key, p)
            else:
                raise ValueError('unexpected trace type')
        for line in base.with_suffix('.hx47log').read_text().splitlines():
            if line.startswith('HX47W '):
                d = fields(line)
                if d['window']=='1':
                    put(hx, (int(d['epoch']),int(d['layer'])), d)
        keys = {k for k,p in rt.items() if p[5]=='1'}
        need(keys == hx.keys() == lookup.keys() == snap.keys(), 'window event coverage')
        epochs = sorted({e for e,l in rt})
        need(epochs and len(rt)==40*len(epochs) and epochs[-1]-epochs[0]+1==len(epochs),
             'incomplete epoch or missing layer')
        if self.last_epoch is not None:
            need(epochs[0]==self.last_epoch+1, 'persistent epoch gap')
        self.last_epoch = epochs[-1]
        widths = []
        for e in epochs:
            group = [rt[e,l] for l in range(40)]
            if any(p[6]=='VERIFY' for p in group):
                need(all(p[6]=='VERIFY' and p[3]==group[0][3] and p[5]=='1'
                         for p in group), f'VERIFY alignment {e}')
                widths.append(int(group[0][3])-1)
        need({l for e,l in keys} == set(range(40)), 'window coverage')
        for k in sorted(keys):
            p, a, s, h = rt[k], lookup[k], snap[k], hx[k]
            need(a[10] == p[6] and s[3] == p[6], f'lookup phase {k}')
            need(int(a[7])==int(h['unique']), f'unique {k}')
            self.emit(f'{base.name} lookup {k}', 1, k[1], int(p[3]), int(a[3]),
                      int(h['rows']), int(s[4]), int(p[4]), int(a[4]), int(a[6]),
                      int(h['managed']), *map(int,a[7:10]), int(h['miss']),
                      *map(int,s[6:9]), *limbs(a[11]), *limbs(a[12]), *limbs(a[13]),
                      *limbs(s[12]), *map(int,p[7:]))
        r = json.loads(base.with_suffix('.json').read_bytes())
        t = r['timings']
        need(r['generation_settings']['speculative.types']=='draft-dflash'
             and r['stop'] and not r['truncated'] and r['stop_type']=='limit'
             and all(type(x) is int and x>=0 for x in r['tokens']), 'invalid final response')
        self.emit(f'{base.name} DFlash', 2, len(r['tokens']), r['tokens_predicted'],
                  t['predicted_n'], *[t['draft_'+f] for f in ('n','verify_rows','n_accepted',
                  'steps','zero_steps','partial_steps','full_steps','rollback_rows',
                  'verify_rows_max')], *sorted(widths))
        ops, evictions = self.pager(base.with_suffix('.pagerlog'))
        layers, exposed = self.protection(base.parent/'qwen.log', case) if case else ([],[])
        return dict(prompt=base.name, epochs=len(epochs), windows=len(keys),
                    misses=sum(int(x['miss']) for x in hx.values()), verify=len(widths),
                    tokens=len(r['tokens']), rollback_rows=t['draft_rollback_rows'],
                    zero_steps=t['draft_zero_steps'], pager_ops=ops, evict_events=evictions,
                    shared_layers=layers, eligible_delta_layers=exposed)


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument('directory',type=Path)
    cli.add_argument('--exe',type=Path,default=Path(__file__).with_name('oracle'))
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument('--single', choices=[f'C{i}' for i in range(7)], help='one cold run directory')
    mode.add_argument('--cold',action='store_true',help='require complete 420-run matrix')
    args = cli.parse_args()
    root = args.directory
    results = []
    if args.single:
        base, = root.glob('p[0-9].txt')
        oracle = Replay()
        row = oracle.prompt(base.with_suffix(''),args.single)
        need(row['pager_ops']>0, 'missing cold pager ops')
        oracle.check(args.exe)
        results.append(dict(row,case=args.single))
    elif args.cold:
        for i in range(10):
            reference = None
            for rep in range(1,7):
                for case in range(7):
                    folder = root/f'r{rep}-p{i}-C{case}'
                    base = folder/f'p{i}'
                    oracle = Replay()
                    row = oracle.prompt(base,f'C{case}')
                    need(row['pager_ops']>0, 'missing cold pager ops')
                    oracle.check(args.exe)
                    r = json.loads(base.with_suffix('.json').read_bytes())
                    identity = r['model'], r['prompt'], r['tokens']
                    if reference is None:
                        reference = identity
                    need(reference==identity, f'{folder} token divergence')
                    results.append(dict(row,case=case,rep=rep))
    else:
        oracle = Replay()
        for i in range(10):
            results.append(oracle.prompt(root/f'p{i}'))
        need(any(row['pager_ops'] for row in results), 'no pager evidence')
        oracle.check(args.exe)
    print(json.dumps(dict(runs=len(results), rows=results,
                          c6='decision_only' if args.cold or args.single=='C6' else 'unobserved',
                          rollback='aggregate_feasible_without_credit_loss')))


if __name__ == '__main__':
    main()
