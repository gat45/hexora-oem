"""HX57 offline replay. Never dispatches work or changes device settings."""
from dataclasses import dataclass, field
from itertools import product
from math import isfinite
from typing import Dict, Optional, Sequence

MIN_MEM_KIB = 768 * 1024
DEVICES = ("htp", "gpu", "cpu")


class StopCampaign(RuntimeError):
    """No safe plan for this snapshot."""


def number(x, *, positive=False):
    if (type(x) not in (int, float) or not isfinite(x) or x < 0
            or (positive and x == 0)):
        raise ValueError(f"invalid measurement: {x!r}")
    return x


def count(x, limit=None):
    if type(x) is not int or x < 0 or (limit is not None and x > limit):
        raise ValueError(f"invalid count: {x!r}")
    return x


def check_ranks(ranks, expected):
    if not 1 <= count(expected) <= 8:
        raise ValueError("expected 1..8 ranks")
    if sorted(count(r) for r in ranks) != list(range(expected)):
        raise ValueError("missing, duplicate or invalid rank")


@dataclass
class HardwareState:
    thermal_status: int = 0
    peak_temp_c: float = 45.0
    prime_cores: int = 2
    performance_cores: int = 6
    prime_freq_mhz: float = 3000.0
    perf_freq_mhz: float = 2500.0
    gpu_available: bool = True
    gpu_busy: float = 0.0
    htp_busy: float = 0.0
    ddr_gbs: float = 32.0
    ufs_latency_ms: float = 1.0
    mem_available_kib: int = 8_000_000
    htp_available: bool = True
    ufs_gbs: Optional[float] = None
    io_ready_ms: float = 0.0
    queue_ms: Dict[str, float] = field(default_factory=dict)
    sync_ms: Dict[str, float] = field(default_factory=dict)
    reduction_ms: float = 0.0
    cpu_reference_mhz: Optional[float] = None
    # Optional frequency scaling only for compute calibrated at a reference clock.
    gpu_freq_mhz: Optional[float] = None
    gpu_reference_mhz: Optional[float] = None
    htp_freq_mhz: Optional[float] = None
    htp_reference_mhz: Optional[float] = None
    # Physical cache snapshot. Each chunk backs slots in ONE layer.
    driver: Optional[str] = None
    thermal_profile: Optional[str] = None
    chunk_budget: Optional[int] = None
    chunks_by_layer: Dict[int, int] = field(default_factory=dict)
    slots_per_chunk: int = 40
    replay: Optional["MoeReplay"] = None

    def guard(self):
        if any(type(x) is not bool for x in (self.htp_available, self.gpu_available)):
            raise ValueError("invalid backend availability")
        if count(self.thermal_status) >= 3 or count(self.mem_available_kib) < MIN_MEM_KIB:
            raise StopCampaign("thermal or memory limit")
        count(self.prime_cores, 2)
        count(self.performance_cores, 6)
        for x in (self.peak_temp_c, self.prime_freq_mhz, self.perf_freq_mhz,
                  self.ufs_latency_ms, self.io_ready_ms, self.reduction_ms):
            number(x)
        for busy in (self.gpu_busy, self.htp_busy):
            if number(busy) > 1:
                raise ValueError("busy outside [0,1]")
        number(self.ddr_gbs, positive=True)
        for x in (self.ufs_gbs, self.cpu_reference_mhz):
            if x is not None:
                number(x, positive=True)
        for freq, ref in ((self.gpu_freq_mhz, self.gpu_reference_mhz),
                          (self.htp_freq_mhz, self.htp_reference_mhz)):
            if freq is not None:
                number(freq, positive=True)
            if ref is not None:
                number(ref, positive=True)
                number(freq, positive=True)
        for times in (self.queue_ms, self.sync_ms):
            for d, t in times.items():
                if d not in DEVICES:
                    raise ValueError(d)
                number(t)
        if not count(self.slots_per_chunk):
            raise ValueError("empty chunk")
        for layer, chunks in self.chunks_by_layer.items():
            count(layer, 39)
            count(chunks)
        if self.chunk_budget is not None:
            if sum(self.chunks_by_layer.values()) > count(self.chunk_budget):
                raise StopCampaign("physical cache budget exceeded")

    def allowed_cpu_cores(self):
        self.guard()
        if not self.prime_freq_mhz:
            return 0
        return min(self.prime_cores, 1) if self.thermal_status >= 2 else self.prime_cores

    def gpu_allowed(self):
        self.guard()
        return self.gpu_available and self.thermal_status < 2 and self.gpu_busy < 0.90


@dataclass(frozen=True)
class MoeReplay:
    """One immutable-by-contract layer snapshot. All times relative to layer start."""
    rows: int
    batch_rows: int
    window: int
    expert_bytes: int
    window_max_rows: int = 8
    split_mode: str = "off"  # cache_oracle C0 explicitly disables A/B
    io_threads: int = 1
    permits: int = 1
    reserve: int = 0
    shared_decode: bool = False
    direct: bool = False
    released: bool = False
    stage2_ready: bool = False
    lookahead: bool = False
    # Name the actual graph arm, never invent a free 4/2/2 dispatch.
    arm: str = "htp"
    layout_ok: bool = False
    all_layers: bool = False
    plan_cached: bool = False
    rpc_ms: float = 0.0
    compile_ms: float = 0.0
    # (slot -> (expert, generation)), for this layer only.
    bindings: Dict[int, tuple] = field(default_factory=dict)
    # In-flight reads already holding one lane/permit each: id -> (end_ms, bytes).
    prefetch: Dict[int, tuple] = field(default_factory=dict)

    def validate(self):
        if not count(self.rows) or self.rows > count(self.batch_rows):
            raise ValueError("invalid row geometry")
        if not count(self.window, 256) or self.rows > count(self.window_max_rows):
            raise StopCampaign("outside decode window")
        for flag in (self.shared_decode, self.direct, self.released, self.stage2_ready,
                     self.lookahead, self.layout_ok, self.all_layers, self.plan_cached):
            if type(flag) is not bool:
                raise ValueError("invalid graph flag")
        count(self.reserve, self.window)
        count(self.expert_bytes)
        if not count(self.io_threads, 256) or not count(self.permits, 256):
            raise StopCampaign("no I/O capacity")
        if len(self.prefetch) > min(self.io_threads, self.permits):
            raise StopCampaign("prefetch exceeds I/O budget")
        number(self.rpc_ms)
        number(self.compile_ms)
        for eid, (end, size) in self.prefetch.items():
            count(eid, 255)
            number(end)
            count(size)
        if self.split_mode not in ("off", "auto", "on"):
            raise ValueError("invalid decode split mode")
        if self.arm not in ("htp", "cpu71", "cpu62", "gpu62"):
            raise ValueError("unknown HX47 arm")

    def split(self, backed):
        # llama-moe-decode-split.h auto policy for a 256-expert model.
        w = min(self.window, backed)
        if (self.split_mode == "off" or self.direct or self.released or not 0 < w < 256 or
                (self.rows == 1 and (self.shared_decode or
                 (self.batch_rows == 1 and self.stage2_ready)))):
            return False
        if self.split_mode == "on":
            return True
        if w > self.reserve:
            w -= self.reserve
        return ((self.rows >= 2 and self.expert_bytes >= 1536 * 1024 and w <= 192)
                or (self.expert_bytes >= 1152 * 1024 and w <= 128)
                or w * 100 <= 256 * 40)

    def route(self, layer):
        if (not self.layout_ok or self.rows > 2 or self.shared_decode or self.reserve
                or self.direct or self.released or self.lookahead or self.prefetch
                or (layer and not (self.all_layers and self.arm == "gpu62"))):
            return ("htp",) * 8
        tail = {"htp": 0, "cpu71": 1, "cpu62": 2, "gpu62": 2}[self.arm]
        return ("htp",) * (8-tail) + (self.arm[:3],) * tail


@dataclass
class BackendCalibration:
    bw_gbs: Optional[float] = None
    c_par_op_s: Optional[float] = None
    ops_per_token: Optional[float] = None
    samples: int = 0
    driver: Optional[str] = None
    thermal: Optional[str] = None
    profile: Optional[str] = None
    independent_bw: bool = False


class CostModel:
    """Independent bandwidth and residual operation cost per backend/context."""
    ALPHA = 0.35

    def __init__(self):
        self.backends = {}

    def state(self, backend):
        return self.backends.setdefault(backend, BackendCalibration())

    def calibrate(self, backend, measured_tps, weight_gb, driver=None, thermal=None,
                  n_ops=None, *, profile=None, traffic_gb=None, measured_bw=None):
        # Without a separate bandwidth observation only effective throughput
        # is identifiable. Do not assign the whole latency to both terms.
        seconds = 1 / number(measured_tps, positive=True)
        number(weight_gb)
        traffic = weight_gb if traffic_gb is None else number(traffic_gb)
        prev = self.state(backend)
        if (driver, thermal, profile) != (prev.driver, prev.thermal, prev.profile):
            prev = BackendCalibration()

        def ema(old, new):
            number(new)
            return new if old is None else old + self.ALPHA * (new - old)

        bw, cost = prev.bw_gbs, prev.c_par_op_s
        independent = prev.independent_bw or measured_bw is not None
        if measured_bw is not None:
            bw = ema(bw if prev.independent_bw else None, number(measured_bw, positive=True))
        if n_ops is not None:
            number(n_ops, positive=True)
        if not independent or (n_ops is None and measured_bw is None):
            independent = False
            bw = ema(None if prev.independent_bw else bw,
                     number(traffic / seconds, positive=True))
            cost = None
        elif n_ops is not None:
            residual = seconds - traffic / (measured_bw or bw)
            if residual < -1e-12:
                raise ValueError("traffic exceeds measured time budget")
            cost = ema(cost, max(0.0, residual) / n_ops)
        result = BackendCalibration(bw, cost, n_ops, prev.samples + 1,
                                    driver, thermal, profile, independent)
        self.backends[backend] = result
        return result

    def predict_tps(self, backend, weight_gb, kv_gb_per_token=0.0, ctx_tokens=4096,
                    n_ops=None, *, traffic_gb=None):
        st = self.state(backend)
        number(weight_gb)
        total = weight_gb if traffic_gb is None else number(traffic_gb)
        total += number(kv_gb_per_token) * count(ctx_tokens)
        if not st.bw_gbs:
            raise ValueError("uncalibrated backend")
        t = total / st.bw_gbs
        if n_ops is not None:
            t += number(n_ops) * (st.c_par_op_s or 0.0)
        return 1 / number(t, positive=True)


@dataclass
class ExpertCost:
    rank: int
    bytes: int
    compute_ms: Dict[str, float] = field(default_factory=dict)
    hot_on: Sequence[str] = ()
    transfer_ms: Dict[str, float] = field(default_factory=dict)
    # None infers RAM residency from an existing mapping on ANY device.
    resident: Optional[bool] = None
    slot: Optional[int] = None
    read_ms: Optional[float] = None
    expert_id: Optional[int] = None
    generation: Optional[int] = None
    # Optional measured DDR traffic (including any staging) per backend.
    ddr_bytes: Dict[str, int] = field(default_factory=dict)
    # Optional fallback for kernels with a calibrated per-operation profile.
    ops: Dict[str, int] = field(default_factory=dict)


@dataclass
class Assignment:
    devices: Dict[int, str]
    estimated_ms: float
    changed: bool
    read_bytes: int
    io_ms: float
    finish_ms: Dict[str, float]
    ddr_floor_ms: float
    dispatch_order: tuple
    phases: tuple = ()
    rpc_count: int = 0
    prefetch_used: int = 0
    prefetch_unused_bytes: int = 0


class Scheduler:
    """Enumerate disjoint assignments, with ready-first dispatch and rank-order reduction."""

    def __init__(self, model=None, hysteresis=0.04, min_dwell=2,
                 margin_tau=None, *, expected_ranks=8):
        self.model = model or CostModel()
        self.hysteresis = number(hysteresis)
        if self.hysteresis >= 1:
            raise ValueError("hysteresis must be below one")
        self.min_dwell = count(min_dwell)
        self.margin_tau = None if margin_tau is None else number(margin_tau)
        check_ranks(range(count(expected_ranks, 8)), expected_ranks)
        self.expected_ranks = expected_ranks
        self._history = {}

    def _prepare(self, experts, hw, layer, cores, profile):
        devices = {"htp": hw.htp_available, "gpu": hw.gpu_allowed(), "cpu": cores > 0}
        clocks = {"cpu": (hw.cpu_reference_mhz, hw.prime_freq_mhz),
                  "htp": (hw.htp_reference_mhz, hw.htp_freq_mhz),
                  "gpu": (hw.gpu_reference_mhz, hw.gpu_freq_mhz)}
        spec = hw.replay
        pending = {}
        if spec:
            spec.validate()
            if len(experts) != 8 or layer not in hw.chunks_by_layer:
                raise ValueError("replay requires top-8 and physical layer budget")
            pending = dict(spec.prefetch)
        depth = min(spec.io_threads, spec.permits) if spec else 1
        lanes = [max(hw.io_ready_ms, t) for t, _ in pending.values()]
        lanes += [hw.io_ready_ms] * (depth - len(lanes))
        io = hw.io_ready_ms
        reads = 0
        jobs = []
        slots, ids = set(), set()
        identified = [ex.expert_id is not None for ex in experts]
        if any(identified) and not all(identified):
            raise ValueError("partial expert identities")
        for ex in experts:
            count(ex.bytes)
            if spec:
                count(ex.expert_id, 255)
                if ex.slot is not None:
                    binding = (ex.expert_id, count(ex.generation))
                    if spec.bindings.get(ex.slot) != binding:
                        raise StopCampaign("stale slot or mismatched expert")
                elif ex.generation is not None:
                    raise ValueError("generation without slot")
            if ((hw.chunk_budget is not None or hw.chunks_by_layer)
                    and "htp" in ex.hot_on and ex.slot is None):
                raise ValueError("HTP cache hit without physical slot")
            if ex.expert_id is not None:
                if count(ex.expert_id) in ids:
                    raise ValueError("duplicate expert")
                ids.add(ex.expert_id)
            if ex.slot is not None:
                capacity = hw.chunks_by_layer.get(layer, 0) * hw.slots_per_chunk
                if count(ex.slot) >= capacity or ex.slot in slots:
                    raise ValueError("duplicate or unbacked physical slot")
                slots.add(ex.slot)
            resident = bool(ex.hot_on) or ex.slot is not None
            if ex.resident is not None and type(ex.resident) is not bool:
                raise ValueError("invalid residency")
            if ex.resident is False and resident:
                raise ValueError("conflicting residency")
            if not set(ex.hot_on) <= set(DEVICES):
                raise ValueError("unknown device")
            ready = 0.0
            if resident or ex.resident:
                if spec and ex.expert_id in pending:
                    raise StopCampaign("in-flight expert also marked resident")
            elif ex.expert_id in pending:
                ready, size = pending.pop(ex.expert_id)
                if size != ex.bytes:
                    raise StopCampaign("incomplete prefetch")
                io = max(io, ready)
            else:
                if ex.read_ms is None:
                    if hw.ufs_gbs is None:
                        raise ValueError("cold expert needs read_ms or UFS bandwidth")
                    duration = hw.ufs_latency_ms + ex.bytes / (hw.ufs_gbs * 1e6)
                else:
                    duration = number(ex.read_ms)
                reads += ex.bytes
                lane = lanes.index(min(lanes))
                ready = lanes[lane] + duration
                lanes[lane] = ready
                io = max(io, ready)
            choices = []
            for d in DEVICES:
                if not devices[d]:
                    continue
                traffic = count(ex.ddr_bytes.get(d, ex.bytes))
                if d in ex.compute_ms:
                    compute = number(ex.compute_ms[d])
                    reference, actual = clocks[d]
                    if reference is not None:
                        compute *= reference / actual
                elif d in ex.ops:
                    st = self.model.state(d)
                    if (st.c_par_op_s is None or
                            (st.profile or "", st.driver, st.thermal) !=
                            (profile, hw.driver, hw.thermal_profile)):
                        continue
                    if not count(ex.ops[d]):
                        raise ValueError("empty operation count")
                    compute = 1000 / self.model.predict_tps(d, traffic / 1e9, n_ops=ex.ops[d])
                else:
                    continue
                # A mapping on another engine is not proof of zero-copy.
                if ex.hot_on and d not in ex.hot_on and d not in ex.transfer_ms:
                    continue
                transfer = number(ex.transfer_ms.get(d, 0.0))
                choices.append((d, ready, number(compute + transfer), traffic))
            if not choices:
                raise StopCampaign(f"rank {ex.rank} has no eligible backend")
            jobs.append(choices)
        if spec:
            # One graph per replay. Never compare a subset of a native arm
            # with a full HTP execution. Fall back atomically before dispatch.
            target = spec.route(layer)
            selected = [[j for j in job if j[0] == d] for job, d in zip(jobs, target)]
            if not all(selected):
                selected = [[j for j in job if j[0] == "htp"] for job in jobs]
            if not all(selected):
                raise StopCampaign("incomplete HTP fallback")
            jobs = selected
        return jobs, reads, io - hw.io_ready_ms, pending

    @staticmethod
    def _timeline(plan, hw, cores):
        end = {}
        lanes = [hw.queue_ms.get("cpu", 0.0)] * cores
        # No bytes can be consumed before their UFS dependencies complete.
        # Every suffix needs at least its volume / shared DDR throughput.
        traffic = 0
        floor = 0.0
        for _, ready, _, size in reversed(plan):
            traffic += size
            floor = max(floor, ready + traffic / (hw.ddr_gbs * 1e6))
        for d, ready, work, size in plan:
            if d == "cpu":
                lane = lanes.index(min(lanes))
                lanes[lane] = max(lanes[lane], ready) + work
                end[d] = max(lanes)
            else:
                start = end.get(d, hw.queue_ms.get(d, 0.0))
                end[d] = max(start, ready) + work
        finish = {d: t + hw.sync_ms.get(d, 0.0) for d, t in end.items()}
        elapsed = max(max(finish.values()), floor) + hw.reduction_ms
        return number(elapsed), finish, floor

    def assign(self, experts, hw, force=False, *, layer=0, phase="decode", profile=""):
        count(layer, 39)
        cores = hw.allowed_cpu_cores()
        experts = sorted(experts, key=lambda e: e.rank)
        check_ranks((e.rank for e in experts), self.expected_ranks)
        jobs, reads, io, pending = self._prepare(experts, hw, layer, cores, profile)
        # All choices for a rank share the same UFS dependency. Preserve
        # rank for ties and return assignments in logical rank order.
        order = tuple(sorted(range(len(jobs)), key=lambda r: jobs[r][0][1]))
        spec = hw.replay
        phases, rpc = (), 0
        if spec:
            backed = hw.chunks_by_layer[layer] * hw.slots_per_chunk
            if not backed or spec.released:
                raise StopCampaign("decode layer not backed")
            hits = tuple(r for r in order if not jobs[r][0][1])
            misses = tuple(r for r in order if jobs[r][0][1])
            # HX47 is a separate graph. Do not invent a second overlapping
            # DSP split for a graph which already partitions the eight ranks.
            htp_only = all(job[0][0] == "htp" for job in jobs)
            if phase == "decode" and htp_only and hits and misses and spec.split(backed):
                phases = (hits, misses)
            else:
                phases = (tuple(range(len(jobs))),)
            order = tuple(r for group in phases for r in group)
            for group in phases:
                barrier = max(jobs[r][0][1] for r in group)
                launch = True
                for rank in group:
                    d, _, work, size = jobs[rank][0]
                    if d == "htp" and launch:
                        work += spec.rpc_ms
                        if not spec.plan_cached:
                            work += spec.compile_ms
                        rpc += 1
                        launch = False
                    jobs[rank] = [(d, barrier, work, size)]
        key = (layer, phase, profile, hw.driver, hw.thermal_profile,
               (spec.arm, spec.rows, spec.batch_rows) if spec else None)
        previous, dwell = self._history.get(key, (None, 0))
        best = old = None
        for plan in product(*jobs):
            devices = tuple(job[0] for job in plan)
            elapsed, finish, floor = self._timeline([plan[r] for r in order], hw, cores)
            candidate = (elapsed, devices, finish, floor)
            if devices == previous:
                old = candidate
            # product preserves HTP / GPU / CPU tie preference.
            if best is None or elapsed < best[0]:
                best = candidate
        # An unavailable device or missing kernel invalidates the old plan
        # before hysteresis. Force overrides both dwell and improvement gates.
        if old is not None and not force and hw.thermal_status < 2:
            if dwell < self.min_dwell or best[0] >= old[0] * (1 - self.hysteresis):
                best = old
        elapsed, devices, finish, floor = best
        changed = devices != previous
        self._history[key] = (devices, 0 if changed else dwell + 1)
        return Assignment(dict(enumerate(devices)), elapsed, changed, reads, io, finish, floor, order,
                          phases, rpc, len(spec.prefetch)-len(pending) if spec else 0,
                          sum(size for _, size in pending.values()))

    def margin_decision(self, margin):
        if (self.margin_tau is None or type(margin) not in (int, float) or not isfinite(margin)
                or margin <= self.margin_tau):
            return "reference_recompute"
        return "accept"


def combine_partials(partials, *, expected_ranks=8):
    """Reduce already weighted outputs, strictly in target rank order."""
    ordered = sorted(partials, key=lambda p: p[0])
    check_ranks((rank for rank, _ in ordered), expected_ranks)
    width = len(ordered[0][1])
    if not width:
        raise ValueError("empty partial")
    out = [0.0] * width
    for _, values in ordered:
        if len(values) != width:
            raise ValueError("partial width mismatch")
        for i, v in enumerate(values):
            out[i] += v
            if not isfinite(out[i]):
                raise ValueError("nonfinite partial or sum")
    return out
