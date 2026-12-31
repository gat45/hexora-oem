"""Build a policy table from real HX54/HX52 capture traces.

Reads p4.txt (RT2 route, L lookup masks, S physical snapshots), p4.pagerlog,
sensors.json and hx52.trace. Uses observed layer, residency bits, physical
backed chunks, thermal/memory and HTP timing; frequencies are the CPH2747
profile defaults (not logged in traces); GPU/CPU compute and UFS latency are
explicit modelled fields, not measured. Python Scheduler is the oracle.
Outputs JSONL in project .tmp and prints a summary.
"""
import argparse, hashlib, json, re, statistics, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from scheduler import HardwareState, ExpertCost, Scheduler  # noqa

DEFAULT_CAPTURES = [
    Path(r"I:\hexora\hx54-full-961f8aa9f7824c7db6d585d139d34a41\r1-T5"),
    Path(r"I:\hexora\hx54-full-961f8aa9f7824c7db6d585d139d34a41\r1-T4"),
    Path(r"I:\hexora\hx54-full-961f8aa9f7824c7db6d585d139d34a41\r1-T3"),
    Path(r"I:\hexora\hx52-p4-20261231\p4-guard"),
    Path(r"I:\hexora\hexora-cold-c6\artifacts\cache_oracle_20261230\routes_pager_persistent"),
]
SLOTS_PER_CHUNK = 40
EXPERT_BYTES = 70778880 // 40   # observed pager chunk bytes / slots per chunk
UFS_GBS = 1.8
DDR_GBS = 32.0
LATENCY_MS = 1.0


def parse_p4(path):
    rt, lk, sn = {}, {}, {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        p = line.split()
        if not p:
            continue
        if p[0] == "RT2":
            ep, layer, rows, nu, win = map(int, p[1:6])
            phase = p[6]
            ids = list(map(int, p[7:]))
            rows_ids = [ids[i * nu:(i + 1) * nu] for i in range(rows)]
            rt[(ep, layer)] = dict(rows=rows, n_used=nu, window=win, phase=phase, rows_ids=rows_ids)
        elif p[0] == "L":
            ep, layer, rows, nu, win, man, uniq, hits, misses = map(int, p[1:10])
            phase = p[10]
            res = int(p[11], 16); hitbits = int(p[12], 16); missbits = int(p[13], 16)
            lk[(ep, layer)] = dict(rows=rows, window=win, phase=phase, unique=uniq,
                                   hits=hits, misses=misses,
                                   resident_ids=[e for e in range(256) if (res >> e) & 1],
                                   hit_ids=[e for e in range(256) if (hitbits >> e) & 1],
                                   miss_ids=[e for e in range(256) if (missbits >> e) & 1])
        elif p[0] == "S":
            ep, layer = int(p[1]), int(p[2])
            phase = p[3]
            rows, window, width, backed, resident, pinned, prot, miss8 = map(int, p[4:12])
            bits = int(p[12], 16)
            sn[(ep, layer)] = dict(phase=phase, rows=rows, window=window, width=width,
                                   backed=backed, resident=resident, pinned=pinned,
                                   protected=prot, miss8=miss8,
                                   experts=[e for e in range(256) if (bits >> e) & 1],
                                   bits=p[12])
    return rt, lk, sn


def parse_hx52(path):
    out = {}
    if not path.is_file():
        return out
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.startswith("HX52 "):
            continue
        d = dict(x.split("=", 1) for x in line.split()[1:] if "=" in x)
        key = (int(d["epoch"]), int(d["layer"]))
        if key not in out and d.get("choice") == "0":
            out[key] = (int(d["window_us"]), int(d["collect_us"]))
    return out


def parse_sensors(path):
    try:
        vals = json.loads(path.read_text())
        return min(x[0] for x in vals), min(x[1] for x in vals)
    except Exception:
        return 0, 8_000_000


def chunk_bytes_from_pager(path):
    if not path.is_file():
        return EXPERT_BYTES
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.startswith("P "):
            continue
        d = dict(x.split("=", 1) for x in line.split()[1:] if "=" in x)
        if d.get("kind") == "op" and d.get("bytes", "").isdigit():
            b = int(d["bytes"])
            if b > 0 and b % SLOTS_PER_CHUNK == 0:
                return b // SLOTS_PER_CHUNK
    return EXPERT_BYTES


def prompt_files(capture_dir):
    files = sorted(Path(capture_dir).glob("p[0-9]*.txt"))
    return files if files else ([Path(capture_dir) / "p4.txt"] if (Path(capture_dir) / "p4.txt").is_file() else [])


def extract_states(capture_dir, max_epochs=None):
    capture_dir = Path(capture_dir)
    hx52 = parse_hx52(capture_dir / "hx52.trace")
    thermal, mem_kib = parse_sensors(capture_dir / "sensors.json")
    key_counts = {}
    states = []
    for pfile in prompt_files(capture_dir):
        prompt = pfile.stem
        rt, lk, sn = parse_p4(pfile)
        if not lk:
            continue
        pager = pfile.with_suffix(".pagerlog")
        ebytes = chunk_bytes_from_pager(pager if pager.is_file() else capture_dir / "p4.pagerlog")
        epochs = sorted({e for (e, l) in sn if any((e, l2) in rt and rt[(e, l2)]["window"] == 1 for l2 in [0])})
        if max_epochs:
            epochs = epochs[:max_epochs]
        states_prompt = 0
        for ep in epochs:
            # snapshots/chunks for all layers at this epoch
            layers_sn = {l: sn[(ep, l)] for l in range(40) if (ep, l) in sn}
            if len(layers_sn) != 40:
                continue
            chunks_by_layer = {l: max(0, v["backed"] // SLOTS_PER_CHUNK) for l, v in layers_sn.items()}
            budget = sum(chunks_by_layer.values())
            if budget <= 0:
                continue
            for layer in range(40):
                if (ep, layer) not in rt or (ep, layer) not in lk:
                    continue
                r = rt[(ep, layer)]
                l = lk[(ep, layer)]
                if r["window"] != 1 or l["window"] != 1 or r["phase"] != "VERIFY":
                    continue
                top8 = []
                for x in r["rows_ids"][0]:
                    if x not in top8:
                        top8.append(x)
                if len(top8) != 8:
                    continue
                snap = layers_sn[layer]
                # S snapshot is taken after missed experts were loaded; L gives the
                # pre-lookup residency and hit/miss masks used by the access.
                resident_set = set(l["resident_ids"])
                capacity = chunks_by_layer[layer] * SLOTS_PER_CHUNK
                res_sorted = sorted(e for e in resident_set)
                slot_of = {e: i for i, e in enumerate(res_sorted) if i < capacity}
                wus, cus = hx52.get((ep, layer), (450, 50))
                htp_compute = max(0.01, (wus / 8.0) / 1000.0) if wus > 0 else 0.06
                # explicit modelled device factors; not measured in traces
                gpu_compute = max(0.02, htp_compute * 1.5)
                cpu_compute = max(0.02, htp_compute * 2.5)
                experts = []
                for rank, eid in enumerate(top8):
                    is_res = eid in resident_set
                    tf = ebytes / (DDR_GBS * 1e6)
                    read_ms = LATENCY_MS + ebytes / (UFS_GBS * 1e6)
                    if is_res:
                        ex = ExpertCost(rank=rank, bytes=ebytes, expert_id=eid,
                                        hot_on=("htp",), slot=slot_of.get(eid),
                                        transfer_ms={"gpu": tf, "cpu": tf},
                                        compute_ms={"htp": htp_compute, "gpu": gpu_compute, "cpu": cpu_compute})
                    else:
                        ex = ExpertCost(rank=rank, bytes=ebytes, expert_id=eid,
                                        resident=False, read_ms=read_ms,
                                        compute_ms={"htp": htp_compute, "gpu": gpu_compute, "cpu": cpu_compute})
                    experts.append(ex)
                hw = HardwareState(
                    thermal_status=max(0, min(2, thermal)),
                    prime_cores=1 if thermal >= 2 else 2,
                    performance_cores=6,
                    prime_freq_mhz=3000.0, perf_freq_mhz=2500.0,
                    gpu_available=True, htp_available=True, gpu_busy=0.0, htp_busy=0.0,
                    ddr_gbs=DDR_GBS, ufs_gbs=UFS_GBS, ufs_latency_ms=LATENCY_MS,
                    mem_available_kib=max(786432, int(mem_kib)),
                    chunks_by_layer=chunks_by_layer, chunk_budget=budget,
                    queue_ms={"htp": 0.0, "gpu": 0.0, "cpu": 0.0},
                    sync_ms={"htp": cus / 1000.0, "gpu": 0.0, "cpu": 0.0},
                    reduction_ms=0.0)
                try:
                    a = Scheduler(expected_ranks=8).assign(experts, hw, layer=layer, phase="decode", profile="trace")
                except Exception as e:
                    # keep invalid states counted but not in table
                    key_counts["error:" + type(e).__name__] = key_counts.get("error:" + type(e).__name__, 0) + 1
                    continue
                state_key = hashlib.sha256(json.dumps({
                    "layer": layer, "thermal": hw.thermal_status, "mem": hw.mem_available_kib,
                    "chunks": chunks_by_layer[layer], "backed_slots": capacity,
                    "resident_bits": l["resident_ids"], "top8": top8,
                    "htp_us": wus, "collect_us": cus,
                }, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:16]
                if state_key in key_counts:
                    continue
                key_counts[state_key] = 1
                states.append(dict(
                    key=state_key, capture=str(capture_dir), prompt=prompt, epoch=ep, layer=layer,
                    phase="decode", resident_count=len(resident_set),
                    hits=l["hits"], misses=l["misses"], miss_ids=l["miss_ids"],
                    chunks_this_layer=chunks_by_layer[layer], chunks_total=budget,
                    top8=top8, hot_rank_mask=sum((1 << i) for i, e in enumerate(top8) if e in resident_set),
                    thermal=hw.thermal_status, mem_kib=hw.mem_available_kib,
                    freq_mhz={"prime": hw.prime_freq_mhz, "perf": hw.perf_freq_mhz,
                              "htp": None, "gpu": None, "source": "profile_default_not_traced"},
                    queues_ms={"htp": 0.0, "gpu": 0.0, "cpu": 0.0},
                    sync_ms=hw.sync_ms, htp_window_us=wus, htp_collect_us=cus,
                    modelled={"expert_bytes": ebytes, "ufs_gbs": UFS_GBS, "ddr_gbs": DDR_GBS,
                              "gpu_factor": 1.5, "cpu_factor": 2.5},
                    devices=a.devices, estimated_ms=a.estimated_ms, read_bytes=a.read_bytes,
                    io_ms=a.io_ms, ddr_floor_ms=a.ddr_floor_ms, dispatch_order=list(a.dispatch_order),
                ))
    return states, key_counts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=HERE.parents[1] / ".tmp" / "hx57_policy_traces")
    ap.add_argument("--capture", action="append", default=[])
    ap.add_argument("--max-epochs", type=int, default=6)
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    caps = [Path(c) for c in args.capture] if args.capture else DEFAULT_CAPTURES
    all_states = []
    per_cap = {}
    for c in caps:
        if not prompt_files(c):
            continue
        states, kc = extract_states(c, args.max_epochs)
        per_cap[str(c)] = dict(states=len(states), errors={k: v for k, v in kc.items() if k.startswith("error:")})
        all_states.extend(states)
        print(f"{c.name}: states={len(states)} errors={per_cap[str(c)]['errors']}", flush=True)
    out_jsonl = args.out / "policy_traces.jsonl"
    with out_jsonl.open("w", encoding="utf-8") as fp:
        for s in all_states:
            fp.write(json.dumps(s, ensure_ascii=False) + "\n")
    layers = sorted({s["layer"] for s in all_states})
    devices = {}
    for s in all_states:
        for d in s["devices"].values():
            devices[d] = devices.get(d, 0) + 1
    prompts = sorted({s.get("prompt") for s in all_states})
    summary = dict(
        captures=per_cap, states=len(all_states), layers=len(layers), prompts=prompts,
        layer_range=[min(layers) if layers else None, max(layers) if layers else None],
        devices=devices,
        partitions=len({tuple(s["devices"].values()) for s in all_states}),
        modelled_note="frequencies=profile defaults not traced; GPU/CPU compute factors=1.5/2.5x HTP; UFS 1.8GB/s, DDR 32GB/s; slots inferred from sorted resident bits, not hardware slot ids",
    )
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2), flush=True)
    return 0 if len(layers) == 40 else 1


if __name__ == "__main__":
    sys.exit(main())
