"""Generate policy vectors for the native HX57 scheduler from the Python oracle.

Key encoding is fixed-point: milliseconds -> nanoseconds, MHz -> kHz,
GB/s -> kB/s (x1e6), busy ratios -> 1e-9. This removes fractional truncation
collisions and includes layer, frequencies, queue/sync state, cache geometry and
the previous assignment / dwell / hysteresis state.
"""
import math, random, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from scheduler import HardwareState, ExpertCost, Scheduler  # noqa

DEV = ("htp", "gpu", "cpu")
FNV_OFF = 1469598103934665603
FNV_P = 1099511628211
MASK64 = (1 << 64) - 1
DEFAULT_HYST = 0.04
DEFAULT_DWELL = 2


def ns(x):
    return int(math.floor(float(x) * 1_000_000 + 0.5))


def khz(x):
    return int(math.floor(float(x) * 1_000 + 0.5))


def rate(x):
    return int(math.floor(float(x) * 1_000_000 + 0.5))


def unit(x):
    return int(math.floor(float(x) * 1_000_000_000 + 0.5))


def prev_tuple(previous):
    if previous is None:
        return None
    if isinstance(previous, dict):
        return tuple(DEV.index(previous[r]) for r in range(8))
    return tuple(previous)


def key_of(hw, experts, layer=0, previous=None, dwell=0, force=False,
           hysteresis=DEFAULT_HYST, min_dwell=DEFAULT_DWELL):
    if hw.replay is not None:
        raise ValueError("native key prototype excludes replay states")
    prev = prev_tuple(previous)
    vals = [
        layer, 0,  # phase: decode
        hw.thermal_status, hw.prime_cores, hw.performance_cores,
        (1 if hw.htp_available else 0) | (2 if hw.gpu_available else 0),
        khz(hw.prime_freq_mhz), khz(hw.perf_freq_mhz),
        -1 if hw.cpu_reference_mhz is None else khz(hw.cpu_reference_mhz),
        -1 if hw.gpu_freq_mhz is None else khz(hw.gpu_freq_mhz),
        -1 if hw.gpu_reference_mhz is None else khz(hw.gpu_reference_mhz),
        -1 if hw.htp_freq_mhz is None else khz(hw.htp_freq_mhz),
        -1 if hw.htp_reference_mhz is None else khz(hw.htp_reference_mhz),
        unit(hw.gpu_busy), unit(hw.htp_busy),
        rate(hw.ddr_gbs), ns(hw.ufs_latency_ms), ns(hw.io_ready_ms), ns(hw.reduction_ms),
        hw.mem_available_kib,
        -1 if hw.ufs_gbs is None else rate(hw.ufs_gbs),
        ns(hw.queue_ms.get("htp", 0.0)), ns(hw.queue_ms.get("gpu", 0.0)),
        ns(hw.queue_ms.get("cpu", 0.0)),
        ns(hw.sync_ms.get("htp", 0.0)), ns(hw.sync_ms.get("gpu", 0.0)),
        ns(hw.sync_ms.get("cpu", 0.0)),
        hw.slots_per_chunk,
        -1 if hw.chunk_budget is None else hw.chunk_budget,
        *[hw.chunks_by_layer.get(l, 0) for l in range(40)],
        0,  # has_replay (always 0 here)
        1 if prev is not None else 0,
        *(prev if prev is not None else (-1,) * 8),
        dwell, 1 if force else 0, unit(hysteresis), min_dwell,
    ]
    for ex in sorted(experts, key=lambda e: e.rank):
        hm = sum((1 << i) for i, d in enumerate(DEV) if d in ex.hot_on)
        tm = sum((1 << i) for i, d in enumerate(DEV) if d in ex.transfer_ms)
        cm = sum((1 << i) for i, d in enumerate(DEV) if d in ex.compute_ms)
        res = -1 if ex.resident is None else (1 if ex.resident else 0)
        vals += [ex.rank, ex.bytes, hm, tm,
                 *[ns(ex.transfer_ms.get(d, 0.0)) for d in DEV],
                 cm,
                 *[ns(ex.compute_ms.get(d, 0.0)) for d in DEV],
                 -1 if ex.read_ms is None else ns(ex.read_ms),
                 res,
                 *[int(ex.ddr_bytes.get(d, -1)) for d in DEV],
                 -1 if ex.slot is None else int(ex.slot),
                 -1 if ex.generation is None else int(ex.generation)]
    h = FNV_OFF
    for v in vals:
        x = v & MASK64
        for _ in range(8):
            h ^= (x & 0xFF)
            h = (h * FNV_P) & MASK64
            x >>= 8
    return h


def solve(hw, experts, layer=0, previous=None, dwell=0, force=False,
          hysteresis=DEFAULT_HYST, min_dwell=DEFAULT_DWELL):
    s = Scheduler(hysteresis=hysteresis, min_dwell=min_dwell, expected_ranks=8)
    prev_codes = prev_tuple(previous)
    if prev_codes is not None:
        hist_key = (layer, "decode", "", hw.driver, hw.thermal_profile, None)
        hist_prev = tuple(DEV[c] if isinstance(c, int) else c for c in prev_codes)
        s._history[hist_key] = (hist_prev, dwell)
    a = s.assign(experts, hw, force=force, layer=layer)
    devs = [DEV.index(a.devices[r]) for r in range(8)]
    k = key_of(hw, experts, layer, previous, dwell, force, hysteresis, min_dwell)
    return dict(hw=hw, experts=sorted(experts, key=lambda e: e.rank), layer=layer,
                previous=prev_codes, dwell=dwell, force=force,
                hysteresis=hysteresis, min_dwell=min_dwell,
                key=k, devices=devs, ms=a.estimated_ms)


def collision_cases():
    """Permanent counterexample: same state except GPU queue 0.01 vs 0.99 ms."""
    experts = [ExpertCost(rank=r, bytes=0, resident=True,
                          compute_ms={"htp": 0.1, "gpu": 0.1}) for r in range(8)]
    out = []
    for q in (0.01, 0.99):
        hw = HardwareState(
            thermal_status=0, prime_cores=2, performance_cores=6,
            gpu_available=True, htp_available=True,
            queue_ms={"htp": 0.0, "gpu": q, "cpu": 0.0},
            sync_ms={"htp": 0.0, "gpu": 0.0, "cpu": 0.0},
            ddr_gbs=32.0, ufs_latency_ms=0.0, io_ready_ms=0.0,
            reduction_ms=0.0, mem_available_kib=8_000_000)
        out.append(solve(hw, experts, layer=0))
    return out


def random_case(rng):
    thermal = rng.choice([0, 1, 2])
    freqs = dict(
        prime_freq_mhz=rng.choice([1800.0, 2000.0, 3000.0]),
        perf_freq_mhz=2500.0,
    )
    if rng.random() < 0.4:
        freqs["cpu_reference_mhz"] = rng.choice([1500.0, 2000.0])
    if rng.random() < 0.4:
        freqs["gpu_reference_mhz"] = 600.0
        freqs["gpu_freq_mhz"] = rng.choice([300.0, 450.0, 600.0])
    if rng.random() < 0.4:
        freqs["htp_reference_mhz"] = 1000.0
        freqs["htp_freq_mhz"] = rng.choice([700.0, 1000.0])
    ufs_gbs = rng.choice([None, 0.9, 1.8])
    hw = HardwareState(
        thermal_status=thermal,
        prime_cores=rng.choice([1, 2]),
        performance_cores=6,
        gpu_available=rng.choice([True, True, False]),
        htp_available=True,
        gpu_busy=rng.choice([0.0, 0.01, 0.35, 0.89, 0.905]),
        htp_busy=rng.choice([0.0, 0.25, 0.75]),
        ddr_gbs=rng.choice([8.0, 16.0, 32.0]),
        ufs_latency_ms=rng.choice([0.0, 0.5, 1.0, 2.0]),
        io_ready_ms=rng.choice([0.0, 0.25, 1.0]),
        reduction_ms=rng.choice([0.0, 0.35, 1.0]),
        queue_ms={d: rng.choice([0.0, 0.01, 0.5, 1.0, 2.25]) for d in DEV},
        sync_ms={d: rng.choice([0.0, 0.01, 0.25, 1.0]) for d in DEV},
        mem_available_kib=8_000_000,
        ufs_gbs=ufs_gbs,
        **freqs,
    )
    avail = ["htp"] + (["gpu"] if hw.gpu_available else []) + (["cpu"] if thermal < 3 else [])
    experts = []
    for r in range(8):
        hot = []
        if rng.random() < 0.3:
            hot = rng.sample(avail, rng.choice([1, min(2, len(avail))]))
        hot_on = tuple(hot)
        compute = {}
        for d in avail:
            if d in hot_on or rng.random() < 0.7:
                compute[d] = rng.choice([0.1, 0.5, 1.0, 2.5, 5.0, 8.0, 12.0, 20.0])
        if not compute:
            compute[avail[0]] = rng.choice([0.1, 1.0, 5.0])
        transfer = {}
        if hot_on:
            for d in compute:
                if d not in hot_on:
                    transfer[d] = rng.choice([0.0, 0.25, 1.0, 2.5, 4.0])
            resident = True
            read_ms = None
            bytes_ = rng.choice([0, 0, 1_000_000, 5_000_000])
        else:
            resident = rng.choice([True, False, None])
            if resident:
                read_ms = None
                bytes_ = rng.choice([0, 1_000_000, 5_000_000])
            else:
                bytes_ = rng.choice([1_000_000, 5_000_000, 10_000_000])
                if ufs_gbs is not None and rng.random() < 0.5:
                    read_ms = None
                else:
                    read_ms = rng.choice([0.1, 0.5, 1.0, 3.25, 10.0])
        if resident is None and read_ms is None and ufs_gbs is None:
            read_ms = 1.0
        experts.append(ExpertCost(
            rank=r, bytes=bytes_, hot_on=hot_on, transfer_ms=transfer,
            compute_ms=compute, resident=resident, read_ms=read_ms,
            ddr_bytes={d: rng.choice([0, 500_000, bytes_]) for d in avail}
            if rng.random() < 0.3 else {}))
    layer = rng.randint(0, 39)
    previous = None
    if rng.random() < 0.35:
        previous = tuple(rng.randrange(3) for _ in range(8))
    dwell = rng.choice([0, 1, 2, 3])
    force = rng.random() < 0.1
    return solve(hw, experts, layer=layer, previous=previous, dwell=dwell,
                 force=force)


def gen(seed=57, n=64):
    rng = random.Random(seed)
    cases = []
    seen = {}
    skipped = 0
    coll = collision_cases()
    if coll[0]["key"] == coll[1]["key"]:
        raise AssertionError("collision counterexample still has equal keys")
    for c in coll:
        seen[c["key"]] = c["devices"]
        cases.append(c)
    # Explicit hysteresis states on layer 11: keep all-HTP while dwell < 2.
    hw0, ex0 = coll[0]["hw"], coll[0]["experts"]
    prev_all_htp = (0,) * 8
    extra = [
        solve(hw0, ex0, layer=11, previous=prev_all_htp, dwell=0, force=False),
        solve(hw0, ex0, layer=11, previous=prev_all_htp, dwell=2, force=False),
        solve(hw0, ex0, layer=11, previous=prev_all_htp, dwell=0, force=True),
    ]
    for c in extra:
        old = seen.get(c["key"])
        if old is not None and old != c["devices"]:
            raise AssertionError("key collision with different policy")
        seen[c["key"]] = c["devices"]
        cases.append(c)
    while len(cases) < n:
        try:
            c = random_case(rng)
        except Exception:
            skipped += 1
            continue
        old = seen.get(c["key"])
        if old is not None:
            if old != c["devices"]:
                raise AssertionError("key collision with different policy")
            continue
        seen[c["key"]] = c["devices"]
        cases.append(c)
    return cases, skipped


def cpp_str(cases):
    out = ["// generated by gen_vectors.py (fixed key: ms->ns, MHz->kHz, GB/s->1e6, ratio->1e9)",
           "static const Case VECTORS[] = {"]
    for c in cases:
        hw = c["hw"]
        prev = c["previous"]
        layers = [hw.chunks_by_layer.get(l, 0) for l in range(40)]
        ints = [
            c["layer"], hw.thermal_status, hw.prime_cores, hw.performance_cores,
            1 if hw.htp_available else 0, 1 if hw.gpu_available else 0,
            1 if hw.ufs_gbs is not None else 0, hw.mem_available_kib,
            1 if hw.cpu_reference_mhz is not None else 0,
            1 if hw.gpu_freq_mhz is not None else 0,
            1 if hw.gpu_reference_mhz is not None else 0,
            1 if hw.htp_freq_mhz is not None else 0,
            1 if hw.htp_reference_mhz is not None else 0,
            hw.slots_per_chunk,
            -1 if hw.chunk_budget is None else hw.chunk_budget,
        ]
        chunks = "{" + ",".join(map(str, layers)) + "}"
        prev_arr = "{" + ",".join(map(str, prev if prev is not None else (-1,) * 8)) + "}"
        hist_text = ",".join([
            str(1 if prev is not None else 0), prev_arr,
            str(c["dwell"]), str(1 if c["force"] else 0), str(c["min_dwell"]),
        ])
        fp_head = [
            float(hw.ufs_gbs if hw.ufs_gbs is not None else 0.0),
            float(hw.prime_freq_mhz), float(hw.perf_freq_mhz),
            float(hw.cpu_reference_mhz if hw.cpu_reference_mhz is not None else 0.0),
            float(hw.gpu_freq_mhz if hw.gpu_freq_mhz is not None else 0.0),
            float(hw.gpu_reference_mhz if hw.gpu_reference_mhz is not None else 0.0),
            float(hw.htp_freq_mhz if hw.htp_freq_mhz is not None else 0.0),
            float(hw.htp_reference_mhz if hw.htp_reference_mhz is not None else 0.0),
            float(hw.gpu_busy), float(hw.htp_busy),
            float(hw.ddr_gbs), float(hw.ufs_latency_ms),
            float(hw.io_ready_ms), float(hw.reduction_ms),
        ]
        fp_queue = "{" + ",".join(repr(float(hw.queue_ms.get(d, 0.0))) for d in DEV) + "}"
        fp_sync = "{" + ",".join(repr(float(hw.sync_ms.get(d, 0.0))) for d in DEV) + "}"
        fp_text = ",".join(repr(x) for x in fp_head) + "," + fp_queue + "," + fp_sync + "," + repr(float(c["hysteresis"]))
        e_strs = []
        for e in c["experts"]:
            hm = sum((1 << i) for i, d in enumerate(DEV) if d in e.hot_on)
            tm = sum((1 << i) for i, d in enumerate(DEV) if d in e.transfer_ms)
            cm = sum((1 << i) for i, d in enumerate(DEV) if d in e.compute_ms)
            res = -1 if e.resident is None else (1 if e.resident else 0)
            ei = [e.rank, e.bytes, hm, tm, cm, res,
                  1 if e.read_ms is not None else 0]
            eddr = "{" + ",".join(str(int(e.ddr_bytes.get(d, -1))) for d in DEV) + "}"
            etail = [-1 if e.slot is None else int(e.slot),
                     -1 if e.generation is None else int(e.generation)]
            etr = "{" + ",".join(repr(float(e.transfer_ms.get(d, 0.0))) for d in DEV) + "}"
            eco = "{" + ",".join(repr(float(e.compute_ms.get(d, 0.0))) for d in DEV) + "}"
            eread = repr(float(e.read_ms if e.read_ms is not None else 0.0))
            e_strs.append("{" + ",".join(map(str, ei)) + "," + eddr + "," +
                          ",".join(map(str, etail)) + "," + etr + "," + eco + "," + eread + "}")
        parts = ["{" + ",".join(map(str, ints)) + "," + chunks + "," + hist_text]
        parts.append("," + fp_text)
        parts.append(",{" + ",".join(e_strs) + "}")
        devcodes = [int(d) if not isinstance(d, str) else DEV.index(d) for d in c["devices"]]
        parts.append("," + str(c["key"]) + "ULL,{" + ",".join(map(str, devcodes)) + "}," + repr(float(c["ms"])))
        out.append("".join(parts) + "},")
    out.append("};")
    out.append(f"static const int NVECTORS = {len(cases)};")
    pol = sorted((c["key"], [int(d) if not isinstance(d, str) else DEV.index(d) for d in c["devices"]]) for c in cases)
    out.append("static const Policy POLICIES[] = {")
    for k, devs in pol:
        out.append("{" + str(k) + "ULL,{" + ",".join(map(str, devs)) + "}},")
    out.append("};")
    out.append(f"static const int NPOLICIES = {len(pol)};")
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    out = Path(sys.argv[1])
    n = int(sys.argv[3]) if len(sys.argv) > 3 else 64
    cases, skipped = gen(int(sys.argv[2]) if len(sys.argv) > 2 else 57, max(64, n))
    out.write_text(cpp_str(cases), encoding="utf-8")
    print(f"wrote {out} cases={len(cases)} skipped={skipped}")
