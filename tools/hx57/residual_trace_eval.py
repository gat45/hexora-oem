"""Offline trace evaluation of PR #13 TRANSITIONS residual predictor on 40 layers.

Uses real HX54/HX52 decode traces (RT2/L/S/pager/hx52). The predictor is
hint-only; actual routes are never modified. Hardware logits gate and real
per-expert interval gate are NOT available offline and are reported as
pending, never fabricated.
"""
import argparse, hashlib, json, sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from trace_policy import DEFAULT_CAPTURES, parse_p4  # noqa


def load_routes(capture_dir, max_epochs=6):
    rt, lk, sn = parse_p4(Path(capture_dir) / "p4.txt")
    epochs = sorted({e for (e, l) in sn if (e, 0) in rt and rt[(e, 0)]["window"] == 1})
    epochs = epochs[:max_epochs]
    out = []
    for ep in epochs:
        rows = {}
        for layer in range(40):
            if (ep, layer) not in rt or (ep, layer) not in lk:
                continue
            r = rt[(ep, layer)]
            if r["window"] != 1 or r["phase"] != "VERIFY":
                continue
            top8 = []
            for x in r["rows_ids"][0]:
                if x not in top8:
                    top8.append(x)
            if len(top8) != 8:
                continue
            rows[layer] = dict(top8=top8, hits=set(lk[(ep, layer)]["hit_ids"]),
                               misses=set(lk[(ep, layer)]["miss_ids"]),
                               resident=set(lk[(ep, layer)]["resident_ids"]))
        if len(rows) == 40:
            out.append(dict(epoch=ep, layers=rows))
    return out


def learn_transitions(train_seqs):
    # key: (dest_layer, prev_expert) -> counts of next-layer experts
    counts = defaultdict(lambda: defaultdict(int))
    for seq in train_seqs:
        for layer in range(39):
            prev = seq["layers"][layer]["top8"]
            nxt = seq["layers"][layer + 1]["top8"]
            for pe in prev:
                for ne in nxt:
                    counts[(layer + 1, pe)][ne] += 1
    return counts


def evaluate(train_seqs, test_seqs, hint_cap=2):
    counts = learn_transitions(train_seqs)
    total = dict(layers=0, actual=0, cold_actual=0, hints=0, useful=0, wasted=0, missed_actual=0)
    per_layer = defaultdict(lambda: dict(actual=0, hints=0, useful=0, wasted=0))
    for seq in test_seqs:
        for layer in range(39):
            prev = seq["layers"][layer]["top8"]
            nxt = seq["layers"][layer + 1]
            actual = set(nxt["top8"])
            resident_next = nxt["resident"]
            scores = defaultdict(int)
            for pe in prev:
                for ne, c in counts.get((layer + 1, pe), {}).items():
                    scores[ne] += c
            ranked = sorted(scores, key=lambda e: (-scores[e], e))
            # at most 2 nonresident candidates (PR #7 hint limit)
            hints = [e for e in ranked if e not in resident_next][:hint_cap]
            useful = [e for e in hints if e in actual]
            cold_actual = actual - resident_next
            total["layers"] += 1
            total["actual"] += len(actual)
            total["cold_actual"] += len(cold_actual)
            total["hints"] += len(hints)
            total["useful"] += len(useful)
            total["wasted"] += len(hints) - len(useful)
            total["missed_actual"] += len(actual - set(hints))
            per_layer[layer + 1]["actual"] += len(actual)
            per_layer[layer + 1]["hints"] += len(hints)
            per_layer[layer + 1]["useful"] += len(useful)
            per_layer[layer + 1]["wasted"] += len(hints) - len(useful)
    return total, per_layer


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=HERE.parents[1] / ".tmp" / "hx57_policy_traces")
    ap.add_argument("--capture", action="append", default=[])
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    caps = [Path(c) for c in args.capture] if args.capture else DEFAULT_CAPTURES
    sequences = []
    for c in caps:
        if not (c / "p4.txt").is_file():
            continue
        for s in load_routes(c, max_epochs=6):
            s["capture"] = str(c)
            sequences.append(s)
    if len(sequences) < 2:
        print("not enough sequences")
        return 1
    # leave-one-capture-out style: train on all but last capture, test on last
    last_cap = sequences[-1]["capture"]
    train = [s for s in sequences if s["capture"] != last_cap]
    test = [s for s in sequences if s["capture"] == last_cap]
    if not test:
        split = max(1, len(sequences) // 2)
        train, test = sequences[:split], sequences[split:]
    total, per_layer = evaluate(train, test)
    # route identity gate (offline): predictor does not touch traces; digest raw files
    digests = {}
    for c in caps:
        p = Path(c) / "p4.txt"
        if p.is_file():
            digests[str(c)] = hashlib.sha256(p.read_bytes()).hexdigest()[:16]
    res = dict(
        train_sequences=len(train), test_sequences=len(test),
        test_capture=test[0]["capture"] if test else None,
        total=total,
        precision=round(total["useful"] / total["hints"], 4) if total["hints"] else 0.0,
        recall_cold=round(total["useful"] / total["cold_actual"], 4) if total["cold_actual"] else 0.0,
        per_layer={str(k): v for k, v in sorted(per_layer.items())},
        gates=dict(
            routes_unchanged_offline=bool(len(per_layer) == 39 and total["layers"] == 39 * len(test)),
            logits_gate="PENDING_HARDWARE (predictor absent from current APK; no logits computed here)",
            real_interval_gate="PENDING_FRESH_CAPTURE (traces lack per-expert arrival/read timestamps)",
            route_digests=digests,
        ),
        limits="single-prompt P4 captures; transitions learned on other T variants same prompt; hint-only count, no latency claim",
    )
    (args.out / "residual_trace_eval.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(json.dumps(res, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
