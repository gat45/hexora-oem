#!/usr/bin/env python3
"""Test decisif P1 sur CPH2747 : P2 froid vs repete sous differentes charges.

Groupes (chaque session = redemarrage app, P2 froid puis P2 repete, charge maintenue) :
  N : HTP seul (A = froid, B = repete)
  V : HTP + charge Vulkan officielle 0.5.16 (C = froid, D = repete)
  C : HTP + charge CPU 4 threads (E froid/repete)
  M : HTP + charge memoire memcpy 512 Mio (F froid/repete)

Ordres alternes (avant/arriere) sur 6 repetitions. Releve frequences DDR/GPU/CPU,
temperatures, RAM, telemetrie MoE (miss/pread/wait), compteurs DFlash2 par requete.
Aucun kill de processus externe : les charges sortent sur fichier sentinelle.
"""
import argparse
import json
import os
import re
import statistics
import subprocess
import time
import urllib.request

ADB = r"C:\Program Files\platform-tools\adb.exe"
SERIAL = "3B15BK0067A00000"
TOKEN = open(str(__import__("pathlib").Path(__file__).resolve().parents[1] / ".tmp" / "token.txt"), encoding="utf-8").read().strip()
BASE = "http://127.0.0.1:8790"
PKG = "com.hexora.harness"
RUNTIME_LOG = "/data/user/0/com.hexora.harness/files/models/qwen4-35b-a3b-q40/models/runtime.log"
PROMPT = "Compte de 1 a 30 en francais, separes par des virgules."
MAXTOK = 64
H = {"X-Hexora-Token": TOKEN, "Content-Type": "application/json"}
STOP = {
    "V": "/data/local/tmp/hx_stop_vk",
    "C": "/data/local/tmp/hx_stop_cpu",
    "M": "/data/local/tmp/hx_stop_mem",
}
FREQ_CSV_DEV = "/data/local/tmp/p1_freq.csv"
FREQ_CSV_HOST = r"I:\hexora\hexora-harness\artifacts\p1_decisive_freq_20261230.csv"
OUT_DEFAULT = r"I:\hexora\hexora-harness\artifacts\p1_decisive_abba6_20261230.json"
LABELS = {
    "N": ("A", "B"),
    "V": ("C", "D"),
    "C": ("E", "E_rep"),
    "M": ("F", "F_rep"),
}


def adb(*args, timeout=120):
    p = subprocess.run([ADB, "-s", SERIAL, *args], capture_output=True, timeout=timeout)
    return p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


def root(cmd, timeout=60):
    return adb("shell", "su -mm -c " + json.dumps(cmd, ensure_ascii=False), timeout=timeout)[0]


def root_err(cmd, timeout=60):
    o, e = adb("shell", "su -mm -c " + json.dumps(cmd, ensure_ascii=False), timeout=timeout)
    return o, e


def http_status(timeout=3):
    try:
        r = urllib.request.Request(BASE + "/qwen/status", headers={"X-Hexora-Token": TOKEN})
        with urllib.request.urlopen(r, timeout=timeout) as x:
            return x.read().decode("utf-8", "replace")
    except Exception as e:
        return "ERR:" + repr(e)


def telemetry():
    r = urllib.request.Request(BASE + "/qwen/telemetry", headers={"X-Hexora-Token": TOKEN})
    with urllib.request.urlopen(r, timeout=8) as x:
        d = json.loads(x.read().decode("utf-8", "replace"))
    moe = d.get("moe_stats")
    if isinstance(moe, str):
        try:
            moe = json.loads(moe)
        except Exception:
            pass
    api = d.get("api_telemetry")
    if isinstance(api, str):
        try:
            api = json.loads(api)
        except Exception:
            pass
    return {"raw_gpu": d.get("gpu"), "moe_stats": moe, "api_telemetry": api,
            "warnings": d.get("debug_env_warnings"), "stale": d.get("stale_debug_props")}


def telemetry_delta(before, after, keys):
    out = {}
    mb = (before or {}).get("moe_stats") or {}
    ma = (after or {}).get("moe_stats") or {}
    for k in keys:
        if k in mb and k in ma and isinstance(mb[k], (int, float)) and isinstance(ma[k], (int, float)):
            out[k] = ma[k] - mb[k]
    return out


MOE_KEYS = ["expert_demand_miss", "expert_pread_bytes", "expert_wait_ns", "miss", "unique",
            "moe_window_slots_cur", "pressure_tier"]


def parse_log_block(log_text):
    lines = log_text.splitlines()
    idx = None
    for i, ln in enumerate(lines):
        if "slot launch_slot_" in ln:
            idx = i
    if idx is None:
        return {"parsed": False, "tail": lines[-20:]}
    block = lines[idx:]
    text = "\n".join(block)
    out = {"parsed": True, "task_line": block[0]}
    m = re.search(r"prompt eval time =\s*([\d.]+) ms /\s*(\d+) tokens \(\s*([\d.]+) ms per token,\s*([\d.]+) tokens per second\)", text)
    if m:
        out["prompt_eval_ms"] = float(m.group(1))
        out["prompt_eval_tokens"] = int(m.group(2))
        out["prompt_ms_per_tok"] = float(m.group(3))
        out["prompt_tps"] = float(m.group(4))
    m = re.search(r"(?m)^\s*eval time =\s*([\d.]+) ms /\s*(\d+) tokens \(\s*([\d.]+) ms per token,\s*([\d.]+) tokens per second\)", text)
    if m:
        out["eval_ms"] = float(m.group(1))
        out["eval_tokens"] = int(m.group(2))
        out["eval_ms_per_tok"] = float(m.group(3))
        out["eval_tps"] = float(m.group(4))
    m = re.search(r"total time =\s*([\d.]+) ms /\s*(\d+) tokens", text)
    if m:
        out["total_time_ms"] = float(m.group(1))
        out["total_tokens"] = int(m.group(2))
    m = re.search(r"draft acceptance = ([\d.]+) \(\s*(\d+) accepted /\s*(\d+) generated\)", text)
    if m:
        out["draft_acceptance"] = float(m.group(1))
        out["draft_accepted"] = int(m.group(2))
        out["draft_generated"] = int(m.group(3))
    m = re.search(r"draft steps = (\d+), avg_verify_rows = ([\d.]+) \(max (\d+)\), zero = (\d+), partial = (\d+), full = (\d+), rollback_rows = (\d+), avg_step_ms = ([\d.]+)", text)
    if m:
        out["draft_steps"] = int(m.group(1))
        out["avg_verify_rows"] = float(m.group(2))
        out["max_verify_rows"] = int(m.group(3))
        out["zero_steps"] = int(m.group(4))
        out["partial_steps"] = int(m.group(5))
        out["full_steps"] = int(m.group(6))
        out["rollback_rows"] = int(m.group(7))
        out["avg_step_ms"] = float(m.group(8))
    m = re.search(r"io-adaptive plans=(\d+) updates=(\d+) avg_k=([\d.]+).*?hi_hit=(\d+) hit=([\d.]+)% miss1=([\d.]+) t_miss=([\d.]+)ms t_base=([\d.]+)ms t_dft=([\d.]+)ms", text)
    if m:
        out["io_plans"] = int(m.group(1))
        out["io_avg_k"] = float(m.group(3))
        out["io_hi_hit"] = int(m.group(4))
        out["io_hit_pct"] = float(m.group(5))
        out["io_miss1_pct"] = float(m.group(6))
        out["io_t_miss_ms"] = float(m.group(7))
        out["io_t_base_ms"] = float(m.group(8))
        out["io_t_dft_ms"] = float(m.group(9))
    out["raw_lines"] = [ln for ln in block if any(k in ln for k in (
        "prompt eval time", "eval time =", "total time =", "draft acceptance", "draft steps",
        "io-adaptive", "graphs reused"))]
    return out


def get_log_block():
    txt = root("tail -n 260 " + RUNTIME_LOG + " 2>/dev/null")
    return parse_log_block(txt)


def complete():
    body = json.dumps({"prompt": PROMPT, "max_tokens": MAXTOK}).encode()
    r = urllib.request.Request(BASE + "/qwen/complete", data=body, headers=H, method="POST")
    t0 = time.time() * 1000
    with urllib.request.urlopen(r, timeout=180) as x:
        o = json.loads(x.read().decode("utf-8", "replace"))
    t1 = time.time() * 1000
    keys = ["ok", "prompt_tokens", "completion_tokens", "content_events", "ttft_ms", "decode_ms",
            "total_ms", "decode_tps", "decode_tps_visibles", "decode_tps_natif", "prefill_tps",
            "prefill_tps_natif", "natif_predicted_n", "natif_prompt_n", "end_to_end_tps",
            "finish_reason"]
    out = {k: o.get(k) for k in keys}
    for ek in ("error", "reason", "detail", "message", "code"):
        if ek in o:
            out[ek] = o.get(ek)
    out["text_head"] = str(o.get("text", ""))[:80]
    out["host_start_ms"] = t0
    out["host_end_ms"] = t1
    out["wall_ms"] = round(t1 - t0)
    return out


def device_offset_ms():
    diffs = []
    for _ in range(3):
        t1 = time.time() * 1000
        out = root("date +%s%3N").strip()
        t2 = time.time() * 1000
        try:
            diffs.append(float(out) - (t1 + t2) / 2)
        except Exception:
            pass
    return statistics.median(diffs) if diffs else 0.0


def wait_ready(limit=50):
    t0 = time.time()
    last = ""
    while time.time() - t0 < limit:
        last = http_status()
        line = last.splitlines()[0] if last else ""
        if line.startswith("prêt"):
            return True, line, round(time.time() - t0, 2)
        if any(k in line for k in ("échec", "empoison", "erreur", "invalide")):
            return False, line, round(time.time() - t0, 2)
        time.sleep(0.5)
    return False, last.splitlines()[0] if last else "timeout", round(time.time() - t0, 2)


def start_load(kind):
    info = {"kind": kind, "popen": None, "start_ms": time.time() * 1000}
    if kind == "N":
        return info
    stop = STOP[kind]
    root("rm -f " + stop)
    info["start_ms"] = time.time() * 1000
    if kind == "V":
        cmd = ("rm -f %s; cd /data/local/tmp/vkprobe0516 && while [ ! -f %s ]; do "
               "LD_LIBRARY_PATH=. ./test-backend-ops perf -b Vulkan0 -o MUL_MAT "
               "-p \"type_a=q4_0,type_b=f32\" > /dev/null 2>&1; done" % (stop, stop))
        info["popen"] = subprocess.Popen([ADB, "-s", SERIAL, "shell", cmd],
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        t0 = time.time()
        active = False
        while time.time() - t0 < 8:
            val = root("cat /sys/class/kgsl/kgsl-3d0/gpu_busy_percentage 2>/dev/null").strip()
            try:
                pct = int(val.split()[0])
            except Exception:
                pct = 0
            if pct > 0:
                active = True
                break
            time.sleep(0.15)
        info["active_observed"] = active
        info["active_ms"] = time.time() * 1000
    else:
        if kind == "C":
            devcmd = "/data/local/tmp/hxload cpu 4 " + stop
            settle = 0.35
        else:
            devcmd = "/data/local/tmp/hxload mem 512 " + stop
            settle = 0.8
        shell_cmd = "rm -f %s; exec %s" % (stop, devcmd)
        info["popen"] = subprocess.Popen([ADB, "-s", SERIAL, "shell", "su -mm -c " + json.dumps(shell_cmd)],
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(settle)
        info["active_ms"] = time.time() * 1000
        info["active_observed"] = info["popen"].poll() is None
    return info


def stop_load(info):
    if not info or info.get("popen") is None:
        return {"stop_ms": time.time() * 1000, "returncode": None}
    kind = info["kind"]
    stop = STOP[kind]
    root("touch " + stop)
    t_stop = time.time() * 1000
    res = {"stop_ms": t_stop, "returncode": None}
    p = info["popen"]
    try:
        p.communicate(timeout=60)
        res["returncode"] = p.returncode
    except subprocess.TimeoutExpired:
        res["timeout"] = True
        p.kill()
        try:
            p.communicate(timeout=5)
        except Exception:
            pass
        res["returncode"] = p.returncode
    root("rm -f " + stop)
    return res


def read_temps():
    out = root("cat /sys/class/kgsl/kgsl-3d0/temp /sys/class/thermal/thermal_zone47/temp "
               "/sys/class/thermal/thermal_zone36/temp /sys/class/thermal/thermal_zone13/temp "
               "/sys/class/thermal/thermal_zone24/temp 2>/dev/null")
    vals = []
    for ln in out.splitlines():
        try:
            vals.append(int(ln.strip()))
        except Exception:
            pass
    return vals


def cooldown(max_temp_mc=48000, max_wait=120):
    t0 = time.time()
    temps = read_temps()
    while temps and max(temps) > max_temp_mc and time.time() - t0 < max_wait:
        time.sleep(2)
        temps = read_temps()
    return round(time.time() - t0, 1), temps


def run_session(group, rep, session_index, out_path, existing):
    labels = LABELS[group]
    root("rm -f " + RUNTIME_LOG)
    adb("shell", "am force-stop", PKG)
    time.sleep(0.5)
    cool_s, base_temps = cooldown()
    rec = {"index": session_index, "rep": rep, "group": group,
           "cold_label": labels[0], "warm_label": labels[1],
           "cooldown_s": cool_s, "base_temps_mc": base_temps}
    adb("shell", "am", "start", "-n", PKG + "/.MainActivity")
    adb("forward", "tcp:8790", "tcp:8790")
    ok, line, start_s = wait_ready()
    rec.update({"ready": ok, "status": line, "startup_s": start_s,
                "session_host_start_ms": time.time() * 1000})
    print("cooldown", cool_s, "base_temps", base_temps, flush=True)
    print("session", session_index, "rep", rep, group, "ready", ok, "startup", start_s, flush=True)
    if not ok:
        root("rm -f " + RUNTIME_LOG)
        adb("shell", "am force-stop", PKG)
        return rec
    rec["offset_ms"] = device_offset_ms()
    rec["env_props"] = root("cat /data/user/0/com.hexora.harness/files/debug_env.properties 2>/dev/null").strip()
    rec["draft_p_min_prop"] = root("getprop debug.mobiinfer.draft_p_min").strip()
    rec["base_telemetry"] = telemetry()
    load = start_load(group)
    rec["load_start"] = {k: v for k, v in load.items() if k != "popen"}
    # cold P2
    before = telemetry()
    cold = complete()
    cold["telemetry_delta"] = telemetry_delta(before, telemetry(), MOE_KEYS)
    cold["log"] = get_log_block()
    rec["cold"] = cold
    print("  cold", cold.get("decode_tps_natif"), "ttft", cold.get("ttft_ms"),
          "total", cold.get("total_ms"), "acc", cold.get("log", {}).get("draft_acceptance"),
          flush=True)
    # repete P2 (charge maintenue)
    before = telemetry()
    warm = complete()
    warm["telemetry_delta"] = telemetry_delta(before, telemetry(), MOE_KEYS)
    warm["log"] = get_log_block()
    rec["warm"] = warm
    print("  warm", warm.get("decode_tps_natif"), "ttft", warm.get("ttft_ms"),
          "total", warm.get("total_ms"), "acc", warm.get("log", {}).get("draft_acceptance"),
          flush=True)
    rec["load_stop"] = stop_load(load)
    rec["session_host_end_ms"] = time.time() * 1000
    # overlap with load (host ms)
    ls = rec["load_start"].get("active_ms", rec["load_start"]["start_ms"])
    le = rec["load_stop"]["stop_ms"]
    for key in ("cold", "warm"):
        r = rec[key]
        overlap = max(0.0, min(le, r["host_end_ms"]) - max(ls, r["host_start_ms"]))
        dur = max(1.0, r["host_end_ms"] - r["host_start_ms"])
        r["load_overlap_ms"] = round(overlap)
        r["load_overlap_ratio"] = round(overlap / dur, 3)
    root("rm -f " + RUNTIME_LOG)
    adb("shell", "am force-stop", PKG)
    existing["sessions"].append(rec)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(existing, f, ensure_ascii=False, indent=2)
    return rec


def summarize(existing):
    sessions = existing["sessions"]
    summary = {}
    for grp in ("N", "V", "C", "M"):
        rs = [s for s in sessions if s.get("group") == grp and s.get("ready")]
        for phase, labkey in (("cold", "cold_label"), ("warm", "warm_label")):
            rows = []
            for s in rs:
                r = s.get(phase) or {}
                lg = r.get("log") or {}
                if r.get("ok") is not True:
                    continue
                rows.append({
                    "tps": r.get("decode_tps_natif"),
                    "tps_vis": r.get("decode_tps"),
                    "e2e": r.get("end_to_end_tps"),
                    "ttft": r.get("ttft_ms"),
                    "total": r.get("total_ms"),
                    "acc": lg.get("draft_acceptance"),
                    "steps": lg.get("draft_steps"),
                    "avg_rows": lg.get("avg_verify_rows"),
                    "step_ms": lg.get("avg_step_ms"),
                    "miss": (r.get("telemetry_delta") or {}).get("expert_demand_miss"),
                    "pread": (r.get("telemetry_delta") or {}).get("expert_pread_bytes"),
                    "wait_ms": ((r.get("telemetry_delta") or {}).get("expert_wait_ns") or 0) / 1e6,
                    "freq": r.get("freq_stats"),
                })
            if not rows:
                continue
            label = rs[0][labkey] if rs else grp
            def mean(key):
                vals = [x[key] for x in rows if isinstance(x.get(key), (int, float))]
                return round(statistics.mean(vals), 3) if vals else None
            def med(key):
                vals = [x[key] for x in rows if isinstance(x.get(key), (int, float))]
                return round(statistics.median(vals), 3) if vals else None
            summary[f"{grp}_{phase}"] = {
                "label": label, "n": len(rows),
                "tps_mean": mean("tps"), "tps_median": med("tps"),
                "tps_vis_mean": mean("tps_vis"), "e2e_mean": mean("e2e"),
                "ttft_mean": mean("ttft"), "total_mean": mean("total"),
                "acc_mean": mean("acc"), "steps_mean": mean("steps"),
                "avg_rows_mean": mean("avg_rows"), "step_ms_mean": mean("step_ms"),
                "demand_miss_mean": mean("miss"), "pread_mib_mean": round(mean("pread") / 1048576, 1) if mean("pread") else None,
                "wait_ms_mean": mean("wait_ms"),
                "rows": rows,
            }
    existing["summary"] = summary
    return summary


def attach_freq(sessions, csv_path):
    if not os.path.exists(csv_path):
        return
    import csv
    samples = []
    with open(csv_path, "r", encoding="utf-8", errors="replace") as f:
        rd = csv.DictReader(f)
        for row in rd:
            try:
                samples.append({k: float(v) if v not in (None, "") else None for k, v in row.items()})
            except Exception:
                pass
    if not samples:
        return
    fields = ["ddr_khz", "gpu_hz", "gpu_busy_pct", "cpu0_khz", "cpu4_khz", "cpu6_khz",
              "cpu7_khz", "gpu_temp_mc", "tzone_ddr_mc", "tzone_gpuss0_mc",
              "tzone_cpu4_mc", "tzone_cpu1_mc", "memavail_kb"]
    for s in sessions:
        off = s.get("offset_ms", 0.0)
        for phase in ("cold", "warm"):
            r = s.get(phase)
            if not r:
                continue
            a = r["host_start_ms"] + off - 100
            b = r["host_end_ms"] + off + 100
            win = [x for x in samples if x.get("ts_ms") is not None and a <= x["ts_ms"] <= b]
            fs = {"n_samples": len(win)}
            for fld in fields:
                vals = [x.get(fld) for x in win if x.get(fld) is not None]
                if vals:
                    fs[fld + "_mean"] = round(statistics.mean(vals), 2)
                    fs[fld + "_max"] = round(max(vals), 2)
                    fs[fld + "_min"] = round(min(vals), 2)
            gb = [x.get("gpu_busy_pct") for x in win if x.get("gpu_busy_pct") is not None]
            if gb:
                fs["gpu_busy_active_frac"] = round(sum(1 for v in gb if v > 0) / len(gb), 3)
            r["freq_stats"] = fs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=6)
    ap.add_argument("--groups", default="N,V,C,M")
    ap.add_argument("--out", default=OUT_DEFAULT)
    ap.add_argument("--append", action="store_true")
    args = ap.parse_args()
    groups = [g.strip() for g in args.groups.split(",") if g.strip()]
    if not args.append and os.path.exists(args.out):
        os.remove(args.out)
    if os.path.exists(args.out):
        with open(args.out, "r", encoding="utf-8") as f:
            existing = json.load(f)
    else:
        existing = {"meta": {"date": "2026-12-30", "device": "CPH2747", "prompt": PROMPT,
                             "max_tokens": MAXTOK, "reps": args.reps, "groups": groups,
                             "order": "even reps forward N,V,C,M; odd reps reverse M,C,V,N"},
                    "sessions": []}
    # preparation
    root("setprop debug.mobiinfer.draft_p_min ''")
    root("rm -f " + FREQ_CSV_DEV + " /data/local/tmp/hx_p1_stop_sampler")
    for p in STOP.values():
        root("rm -f " + p)
    adb("shell", "am force-stop", PKG)
    adb("forward", "tcp:8790", "tcp:8790")
    sampler = subprocess.Popen([ADB, "-s", SERIAL, "shell",
                                "su -mm -c " + json.dumps("sh /data/local/tmp/p1_sampler.sh " + FREQ_CSV_DEV)],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(0.5)
    idx = len(existing["sessions"])
    try:
        for rep in range(args.reps):
            order = groups if rep % 2 == 0 else list(reversed(groups))
            for grp in order:
                run_session(grp, rep, idx, args.out, existing)
                idx += 1
    finally:
        root("touch /data/local/tmp/hx_p1_stop_sampler")
        try:
            sampler.communicate(timeout=10)
        except Exception:
            sampler.kill()
        adb("shell", "am force-stop", PKG)
        adb("pull", FREQ_CSV_DEV, FREQ_CSV_HOST)
        root("rm -f " + FREQ_CSV_DEV + " /data/local/tmp/hx_p1_stop_sampler")
    attach_freq(existing["sessions"], FREQ_CSV_HOST)
    summarize(existing)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(existing, f, ensure_ascii=False, indent=2)
    print("WROTE", args.out, flush=True)
    for k, v in existing.get("summary", {}).items():
        print(k, "n", v.get("n"), "tps", v.get("tps_mean"), "ttft", v.get("ttft_mean"),
              "acc", v.get("acc_mean"), "steps", v.get("steps_mean"), "miss", v.get("demand_miss_mean"),
              "pread_MiB", v.get("pread_mib_mean"), flush=True)


if __name__ == "__main__":
    main()
