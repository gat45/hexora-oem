#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <limits>
#include <vector>

struct Expert {
    int64_t rank, bytes, hm, tm, cm, res, read_set, ddr[3], slot, gen;
    double tr[3], co[3], read;
};
struct Case {
    int64_t layer, thermal, prime_cores, perf_cores, htp_av, gpu_av;
    int64_t has_ufs_gbs, mem_kib;
    int64_t has_cpu_ref, has_gpu_freq, has_gpu_ref, has_htp_freq, has_htp_ref;
    int64_t slots_per_chunk, chunk_budget;
    int64_t chunks[40];
    int64_t has_prev, prev[8], dwell, force, min_dwell;
    double ufs_gbs, prime_freq, perf_freq, cpu_ref, gpu_freq, gpu_ref, htp_freq, htp_ref;
    double gpu_busy, htp_busy, ddr_gbs, ufs_latency, io_ready, reduction;
    double queue[3], sync[3], hysteresis;
    Expert ex[8];
    uint64_t key;
    int dev[8];
    double ms;
};
struct Policy { uint64_t key; int dev[8]; };
#include "vectors.inc"

struct Choice { int d; double ready, work; int64_t size; };
struct Job { std::vector<Choice> choices; };
struct Timeline { double elapsed, floor; double finish[3]; };

static int64_t ns_of(double x) { return static_cast<int64_t>(std::llround(x * 1e6)); }
static int64_t khz_of(double x) { return static_cast<int64_t>(std::llround(x * 1e3)); }
static int64_t rate_of(double x) { return static_cast<int64_t>(std::llround(x * 1e6)); }
static int64_t unit_of(double x) { return static_cast<int64_t>(std::llround(x * 1e9)); }

static uint64_t fnv_vals(const std::vector<int64_t>& vals) {
    uint64_t h = 1469598103934665603ULL;
    for (int64_t v : vals) {
        uint64_t x = static_cast<uint64_t>(v);
        for (int i = 0; i < 8; ++i) {
            h ^= (x & 0xFF);
            h *= 1099511628211ULL;
            x >>= 8;
        }
    }
    return h;
}

static uint64_t state_key(const Case& c) {
    std::vector<int64_t> vals;
    vals.push_back(c.layer);
    vals.push_back(0); // phase decode
    vals.push_back(c.thermal);
    vals.push_back(c.prime_cores);
    vals.push_back(c.perf_cores);
    vals.push_back((c.htp_av ? 1 : 0) | (c.gpu_av ? 2 : 0));
    vals.push_back(khz_of(c.prime_freq));
    vals.push_back(khz_of(c.perf_freq));
    vals.push_back(c.has_cpu_ref ? khz_of(c.cpu_ref) : -1);
    vals.push_back(c.has_gpu_freq ? khz_of(c.gpu_freq) : -1);
    vals.push_back(c.has_gpu_ref ? khz_of(c.gpu_ref) : -1);
    vals.push_back(c.has_htp_freq ? khz_of(c.htp_freq) : -1);
    vals.push_back(c.has_htp_ref ? khz_of(c.htp_ref) : -1);
    vals.push_back(unit_of(c.gpu_busy));
    vals.push_back(unit_of(c.htp_busy));
    vals.push_back(rate_of(c.ddr_gbs));
    vals.push_back(ns_of(c.ufs_latency));
    vals.push_back(ns_of(c.io_ready));
    vals.push_back(ns_of(c.reduction));
    vals.push_back(c.mem_kib);
    vals.push_back(c.has_ufs_gbs ? rate_of(c.ufs_gbs) : -1);
    for (int d = 0; d < 3; ++d) vals.push_back(ns_of(c.queue[d]));
    for (int d = 0; d < 3; ++d) vals.push_back(ns_of(c.sync[d]));
    vals.push_back(c.slots_per_chunk);
    vals.push_back(c.chunk_budget);
    for (int l = 0; l < 40; ++l) vals.push_back(c.chunks[l]);
    vals.push_back(0); // has_replay: native prototype excludes replay states
    vals.push_back(c.has_prev);
    for (int i = 0; i < 8; ++i) vals.push_back(c.prev[i]);
    vals.push_back(c.dwell);
    vals.push_back(c.force);
    vals.push_back(unit_of(c.hysteresis));
    vals.push_back(c.min_dwell);
    for (int r = 0; r < 8; ++r) {
        const Expert& e = c.ex[r];
        vals.push_back(e.rank);
        vals.push_back(e.bytes);
        vals.push_back(e.hm);
        vals.push_back(e.tm);
        for (int d = 0; d < 3; ++d) vals.push_back(ns_of(e.tr[d]));
        vals.push_back(e.cm);
        for (int d = 0; d < 3; ++d) vals.push_back(ns_of(e.co[d]));
        vals.push_back(e.read_set ? ns_of(e.read) : -1);
        vals.push_back(e.res);
        for (int d = 0; d < 3; ++d) vals.push_back(e.ddr[d]);
        vals.push_back(e.slot);
        vals.push_back(e.gen);
    }
    return fnv_vals(vals);
}

static bool gpu_allowed(const Case& c) {
    return c.gpu_av && c.thermal < 2 && c.gpu_busy < 0.90;
}
static int allowed_cores(const Case& c) {
    if (!(c.prime_freq > 0.0)) return 0;
    int p = static_cast<int>(c.prime_cores);
    return c.thermal >= 2 ? std::min(p, 1) : p;
}
static double scaled_compute(const Case& c, int d, double base, bool& ok) {
    ok = true;
    if (d == 0 && c.has_htp_ref) {
        if (!(c.htp_freq > 0.0)) { ok = false; return 0.0; }
        return base * (c.htp_ref / c.htp_freq);
    }
    if (d == 1 && c.has_gpu_ref) {
        if (!(c.gpu_freq > 0.0)) { ok = false; return 0.0; }
        return base * (c.gpu_ref / c.gpu_freq);
    }
    if (d == 2 && c.has_cpu_ref) {
        if (!(c.prime_freq > 0.0)) { ok = false; return 0.0; }
        return base * (c.cpu_ref / c.prime_freq);
    }
    return base;
}

static bool prepare(const Case& c, Job jobs[8], bool devices[3], int& ncore) {
    devices[0] = c.htp_av != 0;
    devices[1] = gpu_allowed(c);
    ncore = allowed_cores(c);
    devices[2] = ncore > 0;
    double io = c.io_ready;
    for (int r = 0; r < 8; ++r) {
        const Expert& e = c.ex[r];
        bool mapping = (e.hm != 0) || (e.slot >= 0);
        if (e.res == 0 && mapping) return false;
        bool resident = mapping || (e.res == 1);
        double ready = 0.0;
        if (!resident) {
            double duration;
            if (e.read_set) duration = e.read;
            else {
                if (!c.has_ufs_gbs || !(c.ufs_gbs > 0.0)) return false;
                duration = c.ufs_latency + static_cast<double>(e.bytes) / (c.ufs_gbs * 1e6);
            }
            ready = io + duration;
            io = ready;
        }
        Job& j = jobs[r];
        j.choices.clear();
        for (int d = 0; d < 3; ++d) {
            if (!devices[d]) continue;
            if (!(e.cm & (1 << d))) continue;
            if (e.hm != 0 && !(e.hm & (1 << d)) && !(e.tm & (1 << d))) continue;
            bool ok = true;
            double compute = scaled_compute(c, d, e.co[d], ok);
            if (!ok) return false;
            double transfer = (e.tm & (1 << d)) ? e.tr[d] : 0.0;
            int64_t traffic = e.ddr[d] >= 0 ? e.ddr[d] : e.bytes;
            j.choices.push_back({d, ready, compute + transfer, traffic});
        }
        if (j.choices.empty()) return false;
    }
    return true;
}

static Timeline timeline(const Choice plan[8], const int order[8], const Case& c, int ncore) {
    double end[3] = {0, 0, 0};
    bool has_end[3] = {false, false, false};
    std::vector<double> lanes(ncore, c.queue[2]);
    int64_t traffic = 0;
    double floor_ms = 0.0;
    for (int k = 7; k >= 0; --k) {
        const Choice& ch = plan[order[k]];
        traffic += ch.size;
        floor_ms = std::max(floor_ms, ch.ready + static_cast<double>(traffic) / (c.ddr_gbs * 1e6));
    }
    for (int k = 0; k < 8; ++k) {
        const Choice& ch = plan[order[k]];
        if (ch.d == 2) {
            int lane = 0;
            for (int i = 1; i < ncore; ++i) if (lanes[i] < lanes[lane]) lane = i;
            lanes[lane] = std::max(lanes[lane], ch.ready) + ch.work;
            double mx = lanes[0];
            for (int i = 1; i < ncore; ++i) mx = std::max(mx, lanes[i]);
            end[2] = mx; has_end[2] = true;
        } else {
            double start = has_end[ch.d] ? end[ch.d] : c.queue[ch.d];
            end[ch.d] = std::max(start, ch.ready) + ch.work;
            has_end[ch.d] = true;
        }
    }
    double mx_finish = 0.0;
    Timeline t;
    t.floor = floor_ms;
    for (int d = 0; d < 3; ++d) {
        t.finish[d] = has_end[d] ? end[d] + c.sync[d] : 0.0;
        mx_finish = std::max(mx_finish, t.finish[d]);
    }
    t.elapsed = std::max(mx_finish, floor_ms) + c.reduction;
    return t;
}

static bool eval_fixed(const Case& c, const int devcode[8], double& out_ms) {
    Job jobs[8];
    bool dev_ok[3];
    int nc;
    if (!prepare(c, jobs, dev_ok, nc)) return false;
    Choice plan[8];
    for (int r = 0; r < 8; ++r) {
        bool found = false;
        for (const auto& ch : jobs[r].choices) {
            if (ch.d == devcode[r]) { plan[r] = ch; found = true; break; }
        }
        if (!found) return false;
    }
    std::vector<int> idx(8);
    for (int i = 0; i < 8; ++i) idx[i] = i;
    std::stable_sort(idx.begin(), idx.end(), [&](int a, int b) {
        return jobs[a].choices[0].ready < jobs[b].choices[0].ready;
    });
    int order[8];
    for (int i = 0; i < 8; ++i) order[i] = idx[i];
    out_ms = timeline(plan, order, c, nc).elapsed;
    return true;
}

static bool search_best(const Case& c, int devcode[8], double& best_ms) {
    Job jobs[8];
    bool devices[3];
    int ncore;
    if (!prepare(c, jobs, devices, ncore)) return false;
    std::vector<int> idx(8);
    for (int i = 0; i < 8; ++i) idx[i] = i;
    std::stable_sort(idx.begin(), idx.end(), [&](int a, int b) {
        return jobs[a].choices[0].ready < jobs[b].choices[0].ready;
    });
    int order[8];
    for (int i = 0; i < 8; ++i) order[i] = idx[i];
    Choice cur[8];
    int pick[8] = {0, 0, 0, 0, 0, 0, 0, 0};
    bool have = false;
    best_ms = std::numeric_limits<double>::infinity();
    for (;;) {
        for (int r = 0; r < 8; ++r) cur[r] = jobs[r].choices[pick[r]];
        Timeline t = timeline(cur, order, c, ncore);
        if (t.elapsed < best_ms) {
            best_ms = t.elapsed;
            for (int r = 0; r < 8; ++r) devcode[r] = cur[r].d;
            have = true;
        }
        int pos = 7;
        while (pos >= 0 && pick[pos] + 1 >= static_cast<int>(jobs[pos].choices.size())) {
            pick[pos] = 0;
            --pos;
        }
        if (pos < 0) break;
        ++pick[pos];
    }
    if (!have) return false;
    // Hysteresis: Python keeps the previous devices when still valid and
    // dwell < min_dwell or the improvement does not clear the 4% threshold.
    if (c.has_prev && !c.force && c.thermal < 2) {
        int prev_dev[8];
        for (int r = 0; r < 8; ++r) prev_dev[r] = static_cast<int>(c.prev[r]);
        double old_ms;
        if (eval_fixed(c, prev_dev, old_ms)) {
            if (static_cast<double>(c.dwell) < static_cast<double>(c.min_dwell) ||
                best_ms >= old_ms * (1.0 - c.hysteresis)) {
                best_ms = old_ms;
                for (int r = 0; r < 8; ++r) devcode[r] = prev_dev[r];
            }
        }
    }
    return true;
}

static int find_policy(uint64_t key, int devs[8]) {
#ifdef NO_POLICY
    (void) key; (void) devs;
    return 0;
#endif
    int lo = 0, hi = NPOLICIES - 1;
    while (lo <= hi) {
        int mid = (lo + hi) / 2;
        if (POLICIES[mid].key == key) {
            for (int i = 0; i < 8; ++i) devs[i] = POLICIES[mid].dev[i];
            return 1;
        }
        if (POLICIES[mid].key < key) lo = mid + 1; else hi = mid - 1;
    }
    return 0;
}

int main() {
    int fail = 0, hits = 0, misses = 0;
    for (int i = 0; i < NVECTORS; ++i) {
        const Case& c = VECTORS[i];
        uint64_t key = state_key(c);
        if (key != c.key) {
            std::printf("KEY_MISMATCH case=%d got=%016llx want=%016llx\n", i,
                        (unsigned long long)key, (unsigned long long)c.key);
            ++fail; continue;
        }
        int devcode[8];
        int found = find_policy(key, devcode);
        double ms;
        if (found) {
            ++hits;
            if (!eval_fixed(c, devcode, ms)) {
                std::printf("POLICY_INVALID case=%d\n", i); ++fail; continue;
            }
        } else {
            ++misses;
            if (!search_best(c, devcode, ms)) {
                std::printf("NO_PLAN case=%d\n", i); ++fail; continue;
            }
        }
        bool dev_ok = true;
        for (int r = 0; r < 8; ++r) if (devcode[r] != c.dev[r]) dev_ok = false;
        if (!dev_ok || std::fabs(ms - c.ms) > 1e-6) {
            std::printf("FAIL case=%d hit=%d dev=%d ms=%.9f want=%.9f\n", i, found,
                        dev_ok, ms, c.ms);
            ++fail;
        }
    }
    volatile double sink = 0;
    int bench_ops = 0;
    int reps = (misses == 0) ? 2000 : 20;
    auto t0 = std::chrono::steady_clock::now();
    for (int rep = 0; rep < reps; ++rep) {
        for (int i = 0; i < NVECTORS; ++i) {
            const Case& c = VECTORS[i];
            int pol[8];
            double ms;
            if (find_policy(state_key(c), pol)) {
                if (eval_fixed(c, pol, ms)) sink += ms;
            } else {
                if (search_best(c, pol, ms)) sink += ms;
            }
            ++bench_ops;
        }
    }
    auto t1 = std::chrono::steady_clock::now();
    double ns = std::chrono::duration<double, std::nano>(t1 - t0).count() /
                std::max(1, bench_ops);
    std::printf("NATIVE vectors=%d hits=%d misses=%d fail=%d bench_ops=%d ns_per_op=%.1f sink=%.1f\n",
                NVECTORS, hits, misses, fail, bench_ops, ns, (double)sink);
    return fail ? 1 : 0;
}
