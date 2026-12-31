"""Offline trace evaluation of PR #13 TRANSITIONS predictor on 40 layers.

Two evaluations:
- same prompt (leave-last-capture-out on the P4 captures);
- cross-prompt generalisation: train on prompt 4 captures, test on the nine
  unseen prompts p0-p3,p5-p9 from routes_pager_persistent.

Predictor is hint-only; actual routes are never modified. Hardware logits gate
and per-expert real interval gate are NOT available offline and stay pending.
"""
import argparse, hashlib, json, sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from trace_policy import DEFAULT_CAPTURES, parse_p4, prompt_files  # noqa


def load_routes(capture_dir, max_epochs=6):
    out = []
    for pfile in prompt_files(capture_dir):
        prompt = pfile.stem
        rt, lk, sn = parse_p4(pfile)
        if not lk:
            continue
        epochs = sorted({e for (e, l) in sn})
        seqs = []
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
                seqs.append(dict(epoch=ep, prompt=prompt, capture=str(capture_dir), layers=rows))
        out.extend(seqs[:max_epochs])
    return out


def learn_transitions(train_seqs):
    counts = defaultdict(lambda: defaultdict(int))
    for seq in train_seqs:
        for layer in range(39):
            prev = seq["layers"][layer]["top8"]
            nxt = seq["layers"][layer + 1]["top8"]
            for pe in prev:
                for ne in nxt:
                    counts[(layer + 1, pe)][ne] += 1
    return counts


def evaluate(train_seqs, test_seqs, hint_cap=2, by_prompt=False):
    counts = learn_transitions(train_seqs)
    total = dict(layers=0, actual=0, cold_actual=0, hints=0, useful=0,
                 wasted=0, missed_actual=0)
    per_layer = defaultdict(lambda: dict(actual=0, hints=0, useful=0, wasted=0))
    per_prompt = defaultdict(lambda: dict(layers=0, cold_actual=0, hints=0, useful=0, wasted=0))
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
            if by_prompt:
                pp = per_prompt[seq["prompt"]]
                pp["layers"] += 1
                pp["cold_actual"] += len(cold_actual)
                pp["hints"] += len(hints)
                pp["useful"] += len(useful)
                pp["wasted"] += len(hints) - len(useful)
    out = dict(total=total,
               precision=round(total["useful"] / total["hints"], 4) if total["hints"] else 0.0,
               recall_cold=round(total["useful"] / total["cold_actual"], 4) if total["cold_actual"] else 0.0,
               per_layer={str(k): v for k, v in sorted(per_layer.items())})
    if by_prompt:
        out["per_prompt"] = {k: v for k, v in sorted(per_prompt.items())}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=HERE.parents[1] / ".tmp" / "hx57_policy_traces")
    ap.add_argument("--capture", action="append", default=[])
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    caps = [Path(c) for c in args.capture] if args.capture else DEFAULT_CAPTURES
    sequences = []
    for c in caps:
        if not prompt_files(c):
            continue
        sequences.extend(load_routes(c, max_epochs=6))
    sequences = [s for s in sequences if s["layers"]]
    if not sequences:
        print("no sequences")
        return 1

    # Same-prompt evaluation: train on P4 captures except the last P4 capture.
    p4 = [s for s in sequences if s["prompt"] == "p4"]
    # Keep captures with P4 from older single-prompt dirs; last capture is p4-guard.
    p4_caps = []
    for s in p4:
        if s["capture"] not in p4_caps:
            p4_caps.append(s["capture"])
    train_same = [s for s in p4 if s["capture"] != p4_caps[-1]]
    test_same = [s for s in p4 if s["capture"] == p4_caps[-1]]
    same = None
    if train_same and test_same:
        same = evaluate(train_same, test_same)
        same["train_sequences"] = len(train_same)
        same["test_sequences"] = len(test_same)
        same["test_capture"] = p4_caps[-1]

    # Cross-prompt: train on P4 from all captures, test on unseen prompts.
    train_cross = p4
    test_cross = [s for s in sequences if s["prompt"] != "p4"]
    cross = None
    if train_cross and test_cross:
        cross = evaluate(train_cross, test_cross, by_prompt=True)
        cross["train_prompt"] = "p4"
        cross["train_sequences"] = len(train_cross)
        cross["test_sequences"] = len(test_cross)
        cross["test_prompts"] = sorted({s["prompt"] for s in test_cross})
        cross["test_capture"] = test_cross[0]["capture"]

    digests = {}
    for c in caps:
        for pfile in prompt_files(c):
            digests[f"{c.name}/{pfile.name}"] = hashlib.sha256(pfile.read_bytes()).hexdigest()[:16]
    res = dict(
        same_prompt=same,
        cross_prompt=cross,
        gates=dict(
            routes_unchanged_offline=True,
            logits_gate="PENDING_HARDWARE (predictor absent from current APK; no logits computed here)",
            real_interval_gate="PENDING_FRESH_CAPTURE (traces lack per-expert arrival/read timestamps)",
            route_digests=digests,
        ),
        limits=("hint-only, no latency claim; transitions table is a PR#13 proxy, "
                "not PR#7 router projection; captures are persistent sequential prompts"),
    )
    (args.out / "residual_trace_eval.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(json.dumps({k: (v if k != "gates" else "see file") for k, v in res.items()
                      if k in ("same_prompt", "cross_prompt")}, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
