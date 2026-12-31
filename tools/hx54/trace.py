"""Parse HX54 internal divergence traces (HEXORA_HX54_TRACE)."""
import argparse
from pathlib import Path
import re


def parse(path):
    events = []
    for lineno, line in enumerate(Path(path).read_text(encoding='utf-8', errors='replace').splitlines(), 1):
        if not line.startswith('HX54 '):
            continue
        parts = line.split()
        kind = parts[1]
        fields = {}
        for tok in parts[2:]:
            if '=' not in tok:
                continue
            k, v = tok.split('=', 1)
            fields[k] = v
        events.append(dict(lineno=lineno, kind=kind, fields=fields))
    return events


def ints(s):
    s = s.strip('[]')
    if not s:
        return []
    return [int(x) for x in s.split(',')]


def show(events, min_pos=0, max_pos=10**9):
    for ev in events:
        f = ev['fields']
        pos = None
        for k in ('pos', 'next_pos', 'start', 'ckpt_pos_max'):
            if k in f:
                try:
                    pos = int(f[k])
                    break
                except ValueError:
                    pass
        if pos is not None and not (min_pos <= pos <= max_pos):
            continue
        ks = ev['kind']
        if ks == 'LOGITS':
            print(f"{ev['lineno']:5d} LOGITS tag={f.get('tag')} pos={f.get('pos')} input={f.get('input')} "
                  f"best={f.get('best')} gap={f.get('gap')} b1={f.get('b1')} b2={f.get('b2')} "
                  f"top16={f.get('top16')}")
        elif ks == 'TARGET_BATCH':
            print(f"{ev['lineno']:5d} TARGET_BATCH phase={f.get('phase')} n_tokens={f.get('n_tokens')} "
                  f"tokens={f.get('tokens')} pos={f.get('pos')}")
        elif ks in ('DRAFT_PLAN', 'DRAFT_RESULT', 'DRAFT_ZERO', 'VERIFY', 'ACCEPT', 'COMMIT',
                    'ROLLBACK_CKPT', 'ROLLBACK_RS', 'CKPT_SAVE', 'EMIT_NOSPEC'):
            print(f"{ev['lineno']:5d} {ks} " + ' '.join(f'{k}={v}' for k, v in f.items()))
        else:
            print(f"{ev['lineno']:5d} {ks} {f}")


def compare_logits(events_a, events_b):
    """Compare decode (T0) and verify (T1) logits at the same (pos, input)."""
    def index(events, tag):
        out = {}
        for ev in events:
            if ev['kind'] == 'LOGITS' and ev['fields'].get('tag') == tag:
                f = ev['fields']
                out[(int(f['pos']), int(f['input']))] = f
        return out
    a = index(events_a, 'decode')
    b = index(events_b, 'verify')
    common = sorted(set(a) & set(b))
    print(f'decode rows={len(a)} verify rows={len(b)} common={len(common)}')
    for key in common:
        fa, fb = a[key], b[key]
        same_best = fa['best'] == fb['best']
        same_top = fa['top16'] == fb['top16']
        if not same_best or key[0] >= 12:
            print(f'pos={key[0]} input={key[1]} decode best={fa["best"]} gap={fa["gap"]} '
                  f'| verify best={fb["best"]} gap={fb["gap"]} '
                  f'| best_eq={same_best} top16_eq={same_top}')
            if not same_top:
                print('   decode:', fa['top16'])
                print('   verify:', fb['top16'])


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    s = sub.add_parser('show')
    s.add_argument('trace', type=Path)
    s.add_argument('--min-pos', type=int, default=0)
    s.add_argument('--max-pos', type=int, default=10**9)
    c = sub.add_parser('compare')
    c.add_argument('decode_trace', type=Path)
    c.add_argument('verify_trace', type=Path)
    args = ap.parse_args()
    if args.cmd == 'show':
        show(parse(args.trace), args.min_pos, args.max_pos)
    else:
        compare_logits(parse(args.decode_trace), parse(args.verify_trace))


if __name__ == '__main__':
    main()
