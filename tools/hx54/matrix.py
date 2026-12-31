"""HX54 P4 first-divergence matrix (T0-T7), one fresh :qwen process per inference.

All captures are real device /completion calls (stream=false, return_tokens=true)
through the existing cache_oracle capture boundary. Raw artifacts stay outside Git.

Configs (P4 prompt index 4, 32 tokens, greedy seed 42, C0 profile):
  T0  native HTP, DFlash2 OFF (greedy reference, HEXORA_NO_DRAFT=1)
  T1  native HTP, DFlash2 ON
  T2  native HTP + OpenCL init only, DFlash2 ON
  T3  HX47 HTP graph without HX52 router, DFlash2 ON
  T4  HX52 zero table without synchronous logging, DFlash2 ON (patched engine)
  T5  HX52 zero table (guard), DFlash2 ON
  T6  HX52 zero table, DFlash2 OFF
  T7  native HTP, fixed DFlash2 policy (n_max=6 p_min=0.65 adaptive=0), DFlash2 ON
"""
import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re
import sys
import time
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'hx51'))
sys.path.insert(0, str(HERE.parent))
import cache_oracle as hx
import hx51 as host

GUARDED = dict(host.COMMON, HEXORA_OPENCL='1', HEXORA_HX45='serial62',
               HEXORA_HX47_BENCH='htp', HEXORA_HX47_STAGES='0')


def _env(comm):
    return [f'{k}={v}' for k, v in comm.items()]


CONFIGS = {
    'T0': dict(env=_env(host.COMMON) + ['HEXORA_NO_DRAFT=1'], runtime={},
               draft=False, hx52=False,
               desc='native HTP, DFlash2 OFF (greedy reference)'),
    'T1': dict(env=_env(host.COMMON), runtime={}, draft=True, hx52=False,
               desc='native HTP, DFlash2 ON'),
    'T2': dict(env=_env(dict(host.COMMON, HEXORA_OPENCL='1')), runtime={},
               draft=True, hx52=False, desc='native HTP + OpenCL init only'),
    'T3': dict(env=_env(GUARDED), runtime={}, draft=True, hx52=False,
               desc='HX47 HTP graph without HX52 router'),
    'T4': dict(env=_env(GUARDED), runtime={}, draft=True, hx52=True,
               hx52_trace=False,
               desc='HX52 zero table, no synchronous logging (patched engine)'),
    'T5': dict(env=_env(GUARDED), runtime={}, draft=True, hx52=True,
               desc='HX52 zero table current (guard)'),
    'T6': dict(env=_env(GUARDED) + ['HEXORA_NO_DRAFT=1'], runtime={},
               draft=False, hx52=True, desc='HX52 zero table, DFlash2 OFF'),
    'T7': dict(env=_env(host.COMMON) + ['HEXORA_DRAFT_P_MIN=0.65',
                'LLAMA_SPEC_ADAPTIVE=0'],
               runtime={'draft_n_max': 6, 'draft_p_min': 0.65},
               draft=True, hx52=False, desc='native HTP, fixed DFlash2 policy'),
}


def need(cond, msg):
    if not cond:
        raise ValueError(msg)


def check_log(cfg, requested, log, runtime_text):
    need(re.search(r'arch=v81|v81.*HTP|HTP.*v81', log, re.I), 'HTP v81 identity missing')
    need('decode-cache: on cache=' in log, 'decode-cache identity missing')
    for item in requested:
        need(f'debug env {item}' in log, f'env not applied: {item}')
    if cfg['draft']:
        need('MoE runtime: speculative type = draft-dflash' in log,
             'DFlash2 not active')
        need('draft/speculative desactive par HEXORA_NO_DRAFT=1' not in log,
             'unexpected NO_DRAFT')
        need(re.search(r'MoE runtime: draft = .*\(n_max=6 p_min=0\.65 ', log),
             'draft policy signature missing')
    else:
        need('draft/speculative desactive par HEXORA_NO_DRAFT=1' in log,
             'NO_DRAFT not honoured')
        need('MoE runtime: speculative type = draft-dflash' not in log,
             'DFlash2 unexpectedly active')
    if cfg is CONFIGS['T7']:
        need('adaptive=0 base=6 cap=6' in log, 'fixed draft policy not active')
        need('effective_p_min=0.650000' in log, 'fixed p_min not active')
    if cfg['hx52']:
        need('HEXORA_HX52_TABLE=' + '0' * 169 in requested,
             'HX52 zero table missing')
        has_trace = any(x.startswith('HEXORA_HX52_TRACE=') for x in requested)
        need(has_trace == cfg.get('hx52_trace', True),
             'HX52 trace setting mismatch')
    return True


def validate(cfg, resp, n):
    tokens, t = resp['tokens'], resp['timings']
    gs = resp['generation_settings']
    need(resp.get('stop') and not resp.get('truncated') and resp.get('stop_type') == 'limit'
         and len(tokens) == t['predicted_n'] == resp['tokens_predicted'] == n
         and all(type(x) is int and x >= 0 for x in tokens), 'invalid final tokens')
    need(gs['temperature'] == 0 and gs['seed'] == 42 and t['cache_n'] == 0,
         f'wrong generation settings {gs}')
    need(t['predicted_ms'] > 0, 'no predicted_ms')
    types = gs.get('speculative.types')
    if cfg['draft']:
        need(types == 'draft-dflash', f'expected draft-dflash, got {types}')
        need(t.get('draft_steps', 0) > 0 and t.get('draft_n', 0) > 0
             and t.get('draft_verify_rows', 0) > 0
             and 0 <= t.get('draft_n_accepted', 0) <= min(n, t.get('draft_n', 0))
             and 0 <= t.get('draft_rollback_rows', 0) <= t.get('draft_verify_rows', 0),
             'invalid DFlash counters')
    else:
        need(types != 'draft-dflash', f'DFlash still active: {types}')
    return dict(tokens=tokens, validated_tps=(n - 1) * 1000 / t['predicted_ms'],
                timings=t, model=resp['model'], spec_types=types)


def safe_audit(route, hxlog, pager, cold=True):
    rt2 = sum(1 for l in route.splitlines() if l.startswith('RT2 '))
    hx47 = sum(1 for l in hxlog.splitlines() if l.startswith('HX47W '))
    return dict(rt2_lines=rt2, hx47w_lines=hx47,
                route_bytes=len(route), hxlog_bytes=len(hxlog), pager_bytes=len(pager))


def run_one(cfg_name, rep, args, root):
    cfg = CONFIGS[cfg_name]
    dest = root / cfg_name / f'p4-r{rep}'
    if dest.exists():
        raise ValueError(f'already exists: {dest}')
    thermal, mem = host.sensors(args)
    waited = 0
    while not (0 <= thermal < 3 and mem >= 786432):
        if waited > 300:
            raise ValueError(f'thermal or memory guard: {thermal} {mem}')
        time.sleep(10)
        waited += 10
        thermal, mem = host.sensors(args)
    overrides = list(cfg['env'])
    table = '0' * 169 if cfg['hx52'] else None
    ns = SimpleNamespace(adb=args.adb, serial=args.serial, token_file=args.token_file,
                         case='C0', profile='c0', n_predict=32, persistent=False,
                         prompts='4', out=dest, env=overrides, hx52_table=table,
                         hx52_trace=cfg.get('hx52_trace', True),
                         hx54_trace=bool(getattr(args, 'trace', False)) or cfg.get('hx54_trace', False),
                         cache_slots=132)
    original_build_runtime = hx.build_runtime
    original_validate = hx.validate_tokens
    original_active = hx.active
    original_protection = hx.protection_evidence
    original_audit = hx.audit
    original_check = check_log

    def build_runtime(profile, cache_slots):
        raw = json.loads(original_build_runtime(profile, cache_slots))
        raw.update(cfg['runtime'])
        return json.dumps(raw, separators=(',', ':')).encode()

    def validate_proxy(resp, n):
        return validate(cfg, resp, n)

    def active_proxy(case, log):
        return 'T-matrix'

    def protection_proxy(case, log):
        return {}

    def check_proxy(requested, log, runtime_text):
        return check_log(cfg, requested, log, runtime_text)

    # Patch in-process only for this capture.
    hx.build_runtime = build_runtime
    hx.validate_tokens = validate_proxy
    hx.active = active_proxy
    hx.protection_evidence = protection_proxy
    hx.audit = safe_audit
    # cmd_capture does not call check_log; we verify after capture using the saved files.
    try:
        with open(args.log_file, 'a', encoding='utf-8') as lf:
            lf.write(f'START {cfg_name} r{rep} thermal={thermal} mem={mem}\n')
            lf.flush()
            hx.cmd_capture(ns)
    finally:
        hx.build_runtime = original_build_runtime
        hx.validate_tokens = original_validate
        hx.active = original_active
        hx.protection_evidence = original_protection
        hx.audit = original_audit
    requested = json.loads((dest / 'requested.json').read_text())
    log = (dest / 'qwen.log').read_text(encoding='utf-8', errors='replace')
    runtime_text = (dest / 'runtime.json').read_text()
    check_log(cfg, requested, log, runtime_text)
    cap = json.loads((dest / 'capture.json').read_text())['results'][0]
    raw = json.loads((dest / 'p4.json').read_bytes())
    gs = raw.get('generation_settings', {})
    timings = raw.get('timings', {})
    record = dict(config=cfg_name, rep=rep, desc=cfg['desc'],
                  tokens=cap.get('tokens'), validated_tps=cap.get('validated_tps'),
                  prompt=raw.get('prompt'), stop=raw.get('stop'),
                  stop_type=raw.get('stop_type'), tokens_predicted=raw.get('tokens_predicted'),
                  speculative_types=gs.get('speculative.types'),
                  temperature=gs.get('temperature'), seed=gs.get('seed'),
                  timings=timings, thermal=thermal, mem_kib=mem,
                  qwen_log_sha256=hashlib.sha256(log.encode('utf-8')).hexdigest(),
                  requested_sha256=hashlib.sha256(
                      (dest / 'requested.json').read_bytes()).hexdigest())
    if cfg['hx52']:
        trace = dest / 'hx52.trace'
        record['hx52_trace_bytes'] = trace.stat().st_size if trace.exists() else 0
    hx54_trace = dest / 'hx54.trace'
    record['hx54_trace_bytes'] = hx54_trace.stat().st_size if hx54_trace.exists() else 0
    with (root / 'summary.jsonl').open('a', encoding='utf-8') as fp:
        fp.write(json.dumps(record) + '\n')
    with open(args.log_file, 'a', encoding='utf-8') as lf:
        lf.write(f'DONE {cfg_name} r{rep} tokens={record["tokens"]} '
                 f'tps={record["validated_tps"]}\n')
    print(json.dumps(dict(config=cfg_name, rep=rep, tokens=record['tokens'],
                          validated_tps=round(record['validated_tps'], 3),
                          draft_steps=timings.get('draft_steps'),
                          draft_n_accepted=timings.get('draft_n_accepted'),
                          draft_zero_steps=timings.get('draft_zero_steps'),
                          draft_partial_steps=timings.get('draft_partial_steps'),
                          draft_full_steps=timings.get('draft_full_steps'),
                          draft_rollback_rows=timings.get('draft_rollback_rows'))),
          flush=True)
    return record


def device(args):
    selected = args.configs.split(',')
    need(all(c in CONFIGS for c in selected), 'unknown config')
    root = args.out
    root.mkdir(parents=True, exist_ok=True)
    (root / 'matrix.json').write_text(json.dumps(
        {k: dict(desc=v['desc'], env=v['env'], runtime=v['runtime'],
                 draft=v['draft'], hx52=v['hx52']) for k, v in CONFIGS.items()},
        indent=2))
    args.log_file = str(root / 'runner.log')
    for cfg in selected:
        for rep in range(1, args.reps + 1):
            try:
                run_one(cfg, rep, args, root)
            except Exception as exc:
                with (root / 'failures.jsonl').open('a', encoding='utf-8') as fp:
                    fp.write(json.dumps(dict(config=cfg, rep=rep,
                                             error=f'{type(exc).__name__}: {exc}')) + '\n')
                with open(args.log_file, 'a', encoding='utf-8') as lf:
                    lf.write(f'FAIL {cfg} r{rep} {type(exc).__name__}: {exc}\n')
                print(f'FAIL {cfg} r{rep}: {type(exc).__name__}: {exc}', flush=True)


def analyze(args):
    root = args.out
    records = [json.loads(l) for l in (root / 'summary.jsonl').read_text().splitlines() if l.strip()]
    by_cfg = defaultdict(list)
    for r in records:
        by_cfg[r['config']].append(r)
    token_sets = {}
    print('== runs ==')
    for cfg in CONFIGS:
        rs = by_cfg.get(cfg, [])
        if not rs:
            continue
        seqs = {}
        for r in rs:
            seqs.setdefault(tuple(r['tokens']), []).append(r['rep'])
        print(f'{cfg}: {len(rs)} runs, {len(seqs)} distinct sequence(s)')
        for i, (seq, reps) in enumerate(seqs.items()):
            print(f'   seq{i} reps={reps} tokens={list(seq)}')
            if i == 0:
                token_sets[cfg] = list(seq)
    # reference = T0 most frequent or first
    if 'T0' in token_sets:
        ref = token_sets['T0']
        print('\n== first divergence vs T0 (greedy, no draft) ==')
        for cfg, seq in token_sets.items():
            diffs = [i for i, (a, b) in enumerate(zip(ref, seq)) if a != b]
            print(f'{cfg}: {"IDENTICAL" if not diffs else f"first diff index={diffs[0]} n_diff={len(diffs)}"}')
            if diffs:
                i = diffs[0]
                print(f'   T0[{i}]={ref[i]}  {cfg}[{i}]={seq[i]}  '
                      f'context T0={ref[max(0,i-2):i+3]} {cfg}={seq[max(0,i-2):i+3]}')
    # draft stats
    print('\n== draft counters per config (min/median/max) ==')
    for cfg in CONFIGS:
        rs = by_cfg.get(cfg, [])
        if not rs:
            continue
        keys = ['draft_steps', 'draft_n', 'draft_n_accepted', 'draft_zero_steps',
                'draft_partial_steps', 'draft_full_steps', 'draft_rollback_rows',
                'draft_verify_rows', 'draft_step_ms_avg', 'prompt_ms', 'predicted_ms']
        vals = {k: [r['timings'].get(k) for r in rs if r['timings'].get(k) is not None] for k in keys}
        print(cfg, {k: v for k, v in vals.items() if v})
    out = dict(runs=len(records), distinct={c: len({tuple(r['tokens']) for r in rs})
               for c, rs in by_cfg.items()}, configs={
               c: dict(runs=len(rs), first_tokens=rs[0]['tokens'] if rs else None,
                       distinct_sequences=sorted({tuple(r['tokens']) for r in rs}))
               for c, rs in by_cfg.items()})
    (root / 'analysis.json').write_text(json.dumps(out, indent=2))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    d = sub.add_parser('device')
    d.add_argument('--out', type=Path, required=True)
    d.add_argument('--configs', default='T0,T1,T2,T3,T4,T5,T6,T7')
    d.add_argument('--reps', type=int, default=6)
    d.add_argument('--adb', default='adb')
    d.add_argument('--serial', required=True)
    d.add_argument('--token-file', required=True)
    d.add_argument('--trace', action='store_true',
                   help='enable instrumented HX54 trace for every run')
    d.set_defaults(func=device)
    a = sub.add_parser('analyze')
    a.add_argument('--out', type=Path, required=True)
    a.set_defaults(func=analyze)
    args = ap.parse_args()
    args.func(args)


if __name__ == '__main__':
    main()
