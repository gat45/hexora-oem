#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <limits>
#include <vector>

struct Expert { int64_t hm, tm, tr[3], cm, co[3], read, res, ddr[3], bytes; };
struct Case { int64_t hw[18]; uint64_t key; int dev[8]; double ms; Expert ex[8]; };
struct Policy { uint64_t key; int dev[8]; };
#include "vectors.inc"

struct Choice { int d; double ready, work; int64_t size; };
struct Job { std::vector<Choice> choices; };
struct Timeline { double elapsed, floor; double finish[3]; };

static const int DEV[3] = {0, 1, 2};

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
    vals.push_back(0); // layer default
    for (int i = 0; i < 18; ++i) vals.push_back(c.hw[i]);
    // hw layout from generator: thermal, prime, perf, htp_avail, gpu_avail,
    // gpu_busy*1000, htp_busy*1000, ddr_gbs, ufs_latency, io_ready, reduction,
    // queue[3], sync[3], mem_kib
    for (int r = 0; r < 8; ++r) {
        const Expert& e = c.ex[r];
        vals.push_back(r);
        vals.push_back(e.bytes);
        vals.push_back(e.hm);
        vals.push_back(e.tm);
        for (int d = 0; d < 3; ++d) vals.push_back(e.tr[d]);
        vals.push_back(e.cm);
        for (int d = 0; d < 3; ++d) vals.push_back(e.co[d]);
        vals.push_back(e.read);
        vals.push_back(e.res);
        for (int d = 0; d < 3; ++d) vals.push_back(e.ddr[d]);
    }
    return fnv_vals(vals);
}

// hw index helpers
static int64_t prime(const Case& c) { return c.hw[1]; }
static bool htp_avail(const Case& c) { return c.hw[3] != 0; }
static bool gpu_allowed(const Case& c) { return c.hw[4] != 0 && c.hw[0] < 2 && c.hw[5] < 900; }
static double queue(const Case& c, int d) { return static_cast<double>(c.hw[11 + d]); }
static double sync_ms(const Case& c, int d) { return static_cast<double>(c.hw[14 + d]); }
static int cores(const Case& c) {
    int p = static_cast<int>(prime(c));
    return c.hw[0] >= 2 ? std::min(p, 1) : p;
}

static bool prepare(const Case& c, Job jobs[8], bool devices[3], int& ncore) {
    devices[0] = htp_avail(c);
    devices[1] = gpu_allowed(c);
    ncore = cores(c);
    devices[2] = ncore > 0;
    double io = static_cast<double>(c.hw[9]);
    for (int r = 0; r < 8; ++r) {
        const Expert& e = c.ex[r];
        bool resident = e.hm != 0;
        if (e.res == 0 && resident) return false; // conflict validation
        double ready = 0.0;
        if (!(resident || e.res == 1)) {
            double duration;
            if (e.read >= 0) duration = static_cast<double>(e.read);
            else return false; // generator always specifies read_ms for cold
            io += duration;
            ready = io;
        }
        Job& j = jobs[r];
        j.choices.clear();
        for (int d = 0; d < 3; ++d) {
            if (!devices[d]) continue;
            if (!(e.cm & (1 << d))) continue;
            if (e.hm != 0 && !(e.hm & (1 << d)) && !(e.tm & (1 << d))) continue;
            double compute = static_cast<double>(e.co[d]);
            double transfer = (e.tm & (1 << d)) ? static_cast<double>(e.tr[d]) : 0.0;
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
    std::vector<double> lanes(ncore, queue(c, 2));
    int64_t traffic = 0;
    double floor_ms = 0.0;
    for (int k = 7; k >= 0; --k) {
        const Choice& ch = plan[order[k]];
        traffic += ch.size;
        floor_ms = std::max(floor_ms, ch.ready + static_cast<double>(traffic) / (static_cast<double>(c.hw[7]) * 1e6));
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
            double start = has_end[ch.d] ? end[ch.d] : queue(c, ch.d);
            end[ch.d] = std::max(start, ch.ready) + ch.work;
            has_end[ch.d] = true;
        }
    }
    double mx_finish = 0.0;
    Timeline t;
    t.floor = floor_ms;
    for (int d = 0; d < 3; ++d) {
        t.finish[d] = has_end[d] ? end[d] + sync_ms(c, d) : 0.0;
        mx_finish = std::max(mx_finish, t.finish[d]);
    }
    t.elapsed = std::max(mx_finish, floor_ms) + static_cast<double>(c.hw[10]);
    return t;
}

static bool search_best(const Case& c, Job jobs[8], bool devices[3], int ncore,
                        int order[8], Choice best_plan[8], double& best_ms) {
    if (!prepare(c, jobs, devices, ncore)) return false;
    // order by ready then rank (stable)
    std::vector<int> idx(8);
    for (int i = 0; i < 8; ++i) idx[i] = i;
    std::stable_sort(idx.begin(), idx.end(), [&](int a, int b) {
        return jobs[a].choices[0].ready < jobs[b].choices[0].ready;
    });
    for (int i = 0; i < 8; ++i) order[i] = idx[i];
    Choice cur[8];
    for (int i = 0; i < 8; ++i) cur[i] = jobs[i].choices[0];
    bool have = false;
    best_ms = std::numeric_limits<double>::infinity();
    // iterative product enumeration in rank order, choice order htp,gpu,cpu
    for (;;) {
        Timeline t = timeline(cur, order, c, ncore);
        if (t.elapsed < best_ms) {
            best_ms = t.elapsed;
            for (int i = 0; i < 8; ++i) best_plan[i] = cur[i];
            have = true;
        }
        int pos = 7;
        while (pos >= 0) {
            int ci = -1;
            for (size_t k = 0; k < jobs[pos].choices.size(); ++k) {
                if (jobs[pos].choices[k].d == cur[pos].d && jobs[pos].choices[k].work == cur[pos].work) { ci = (int)k; break; }
            }
            if (ci + 1 < (int)jobs[pos].choices.size()) { cur[pos] = jobs[pos].choices[ci + 1]; break; }
            cur[pos] = jobs[pos].choices[0];
            --pos;
        }
        if (pos < 0) break;
    }
    return have;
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

static double eval_fixed(const Case& c, const int devcode[8], bool& ok) {
    ok = false;
    Job jobs[8];
    bool dev_ok[3];
    int nc;
    if (!prepare(c, jobs, dev_ok, nc)) return 0.0;
    Choice plan[8];
    for (int r = 0; r < 8; ++r) {
        bool found = false;
        for (const auto& ch : jobs[r].choices) {
            if (ch.d == devcode[r]) { plan[r] = ch; found = true; break; }
        }
        if (!found) return 0.0;
    }
    std::vector<int> idx(8);
    for (int i = 0; i < 8; ++i) idx[i] = i;
    std::stable_sort(idx.begin(), idx.end(), [&](int a, int b) {
        return jobs[a].choices[0].ready < jobs[b].choices[0].ready;
    });
    int order[8]; for (int i = 0; i < 8; ++i) order[i] = idx[i];
    Timeline t = timeline(plan, order, c, nc);
    ok = true;
    return t.elapsed;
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
        int pol[8];
        int found = find_policy(key, pol);
        int devcode[8];
        if (found) {
            ++hits;
            for (int r = 0; r < 8; ++r) devcode[r] = pol[r];
        } else {
            ++misses;
            bool devices[3]; int ncore;
            Job jobs[8];
            bool dev2[3]; int nc; (void)devices; (void)ncore;
            if (!prepare(c, jobs, dev2, nc)) { std::printf("PREP_FAIL case=%d\n", i); ++fail; continue; }
            int order[8]; Choice best[8]; double best_ms;
            if (!search_best(c, jobs, dev2, nc, order, best, best_ms)) { std::printf("NO_PLAN case=%d\n", i); ++fail; continue; }
            for (int r = 0; r < 8; ++r) devcode[r] = best[r].d;
        }
        bool ok = false;
        double ms = eval_fixed(c, devcode, ok);
        bool dev_ok = true;
        for (int r = 0; r < 8; ++r) if (devcode[r] != c.dev[r]) dev_ok = false;
        if (!ok || !dev_ok || std::fabs(ms - c.ms) > 1e-6) {
            std::printf("FAIL case=%d hit=%d dev=%d ms=%.6f want=%.6f\n", i, found, dev_ok, ms, c.ms);
            ++fail;
        }
    }
    // microbenchmark policy lookup + timeline evaluation
    volatile double sink = 0;
    int bench_hits = 0;
    auto t0 = std::chrono::steady_clock::now();
    for (int rep = 0; rep < 10000; ++rep)
        for (int i = 0; i < NVECTORS; ++i) {
            int pol[8]; bool ok = false;
            if (find_policy(state_key(VECTORS[i]), pol)) {
                sink += eval_fixed(VECTORS[i], pol, ok);
                ++bench_hits;
            }
        }
    auto t1 = std::chrono::steady_clock::now();
    double ns = std::chrono::duration<double, std::nano>(t1 - t0).count() /
                std::max(1, bench_hits);
    std::printf("NATIVE vectors=%d hits=%d misses=%d fail=%d ns_per_lookup=%.1f sink=%.1f\n",
                NVECTORS, hits, misses, fail, ns, (double)sink);
    return fail ? 1 : 0;
}
