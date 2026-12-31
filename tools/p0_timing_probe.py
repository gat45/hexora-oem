#!/usr/bin/env python3
"""P0 timing probe CPH2747 : compteurs decode_split, enveloppe requete, logs.

Expose/consomme les compteurs natifs :
  decode_split_io_ns, decode_split_wait_b_ns, decode_split_hidden_ns,
  decode_split_prof.b_wait_ns, decode_split_prof.a_lock_wait_ns, ...
Chaque requete est encadree par /qwen/telemetry avant/apres (delta cumulatif).
Separe prefill/TTFT/decode via les champs de /qwen/complete et le log runtime.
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
ENV_PATH = "/data/user/0/com.hexora.harness/files/debug_env.properties"
RUNTIME_LOG = "/data/user/0/com.hexora.harness/files/models/qwen4-35b-a3b-q40/models/runtime.log"
H = {"X-Hexora-Token": TOKEN, "Content-Type": "application/json"}

PROMPTS = {
    "P2": ("Compte de 1 a 30 en francais, separes par des virgules.", 64),
    "P1": ("Explique en une phrase pourquoi le ciel est bleu.", 48),
    "FIB": ("Ecris les 10 premiers nombres de Fibonacci separes par des virgules.", 48),
    "SMS": ("请把下面8条消费短信离线整理为 Markdown 消费明细表（表头：| 日期 | 时间 | 商户 | 分类 | 金额(元) |），分类仅从 餐饮/交通/购物/医疗/生活 中选，字段直接沿用原文，最后用一句话列出总笔数，不要额外解释：\n"
            "1. 05-10 08:25 支付宝 星巴克静安寺店 38.00元\n"
            "2. 05-10 12:18 微信支付 老乡鸡徐家汇店 42.50元\n"
            "3. 05-11 09:05 滴滴出行 快车行程 29.80元\n"
            "4. 05-11 19:40 盒马鲜生 长宁来福士店 126.40元\n"
            "5. 05-12 10:15 仁济医院 门诊挂号费 50.00元\n"
            "6. 05-12 14:30 国网电力 5月电费 186.20元\n"
            "7. 05-13 18:10 喜茶 环球港店 19.00元\n"
            "8. 05-14 08:50 地铁出行 2号线车费 5.00元", 128),
}

FLAT_KEYS = [
    "expert_demand_miss", "expert_pread_bytes", "expert_wait_ns", "miss", "unique",
    "decode_split_layers_total", "decode_split_layers_split",
    "decode_split_layers_all_hit", "decode_split_layers_all_miss",
    "decode_split_phase_a_slots", "decode_split_phase_b_slots",
    "decode_split_io_ns", "decode_split_wait_b_ns", "decode_split_hidden_ns",
    "decode_split_profile_enabled",
]
PROF_KEYS = ["layers", "split_layers", "a_pre_lock_ns", "a_lock_wait_ns", "a_plan_ns",
             "a_launch_ns", "a_lookahead_ns", "a_commit_ns", "b_lookahead_ns",
             "b_wait_ns", "b_finish_ns", "b_write_ns"]


def adb(*args, timeout=120):
    p = subprocess.run([ADB, "-s", SERIAL, *args], capture_output=True, timeout=timeout)
    return p.stdout.decode("utf-8", "replace") + p.stderr.decode("utf-8", "replace")


def sh(cmd, timeout=30):
    return adb("shell", cmd, timeout=timeout)


def root(cmd, timeout=30):
    return adb("shell", "su -mm -c " + json.dumps(cmd, ensure_ascii=False), timeout=timeout)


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


def cooldown(max_temp=48000, max_wait=90):
    t0 = time.time()
    temps = read_temps()
    while temps and max(temps) > max_temp and time.time() - t0 < max_wait:
        time.sleep(2)
        temps = read_temps()
    return round(time.time() - t0, 1), temps


def telemetry():
    r = urllib.request.Request(BASE + "/qwen/telemetry", headers={"X-Hexora-Token": TOKEN})
    with urllib.request.urlopen(r, timeout=8) as x:
        d = json.loads(x.read().decode("utf-8", "replace"))
    m = d.get("moe_stats")
    if isinstance(m, str):
        try:
            m = json.loads(m)
        except Exception:
            m = {}
    return m or {}


def delta(a, b, keys):
    out = {}
    for k in keys:
        va, vb = a.get(k), b.get(k)
        if isinstance(va, (int, float)) and isinstance(vb, (int, float)):
            out[k] = vb - va
    return out


def delta_prof(a, b):
    pa = a.get("decode_split_prof") or {}
    pb = b.get("decode_split_prof") or {}
    return {k: pb[k] - pa[k] for k in PROF_KEYS
            if isinstance(pa.get(k), (int, float)) and isinstance(pb.get(k), (int, float))}


def wait_ready(limit=40):
    t0 = time.time()
    while time.time() - t0 < limit:
        try:
            r = urllib.request.Request(BASE + "/qwen/status", headers={"X-Hexora-Token": TOKEN})
            with urllib.request.urlopen(r, timeout=3) as x:
                s = x.read().decode("utf-8", "replace")
            line = s.splitlines()[0] if s else ""
            if line.startswith("prêt"):
                return True, line, round(time.time() - t0, 2)
            if any(k in line for k in ("échec", "empoison", "erreur", "invalide")):
                return False, line, round(time.time() - t0, 2)
        except Exception:
            pass
        time.sleep(0.5)
    return False, "timeout", round(time.time() - t0, 2)


def complete(prompt, max_tokens):
    body = json.dumps({"prompt": prompt, "max_tokens": max_tokens}).encode()
    r = urllib.request.Request(BASE + "/qwen/complete", data=body, headers=H, method="POST")
    t0 = time.time() * 1000
    with urllib.request.urlopen(r, timeout=240) as x:
        o = json.loads(x.read().decode("utf-8", "replace"))
    t1 = time.time() * 1000
    keys = ["ok", "prompt_tokens", "completion_tokens", "ttft_ms", "decode_ms", "total_ms",
            "decode_tps", "decode_tps_natif", "prefill_tps", "prefill_tps_natif",
            "natif_predicted_n", "natif_prompt_n", "end_to_end_tps", "finish_reason"]
    out = {k: o.get(k) for k in keys}
    out["wall_ms"] = round(t1 - t0)
    if not o.get("ok"):
        for k in ("error", "reason", "detail", "message"):
            if k in o:
                out[k] = o.get(k)
    return out


def parse_last_block(log_text):
    lines = log_text.splitlines()
    idx = None
    for i, ln in enumerate(lines):
        if "slot launch_slot_" in ln:
            idx = i
    if idx is None:
        return {}
    block = lines[idx:]
    out = {}
    for ln in block:
        m = re.search(r"prompt eval time =\s*([\d.]+) ms /\s*(\d+) tokens \(\s*([\d.]+) ms per token,\s*([\d.]+) tokens per second\)", ln)
        if m:
            out.update(prompt_eval_ms=float(m.group(1)), prompt_eval_tokens=int(m.group(2)),
                       prompt_tps=float(m.group(4)))
        m = re.search(r"^\s*eval time =\s*([\d.]+) ms /\s*(\d+) tokens \(\s*([\d.]+) ms per token,\s*([\d.]+) tokens per second\)", ln)
        if m:
            out.update(decode_eval_ms=float(m.group(1)), decode_eval_tokens=int(m.group(2)),
                       decode_eval_tps=float(m.group(4)))
        m = re.search(r"draft acceptance = ([\d.]+) \(\s*(\d+) accepted /\s*(\d+) generated\)", ln)
        if m:
            out.update(acceptance=float(m.group(1)), accepted=int(m.group(2)), generated=int(m.group(3)))
        m = re.search(r"draft steps = (\d+), avg_verify_rows = ([\d.]+) \(max (\d+)\), zero = (\d+), partial = (\d+), full = (\d+), rollback_rows = (\d+), avg_step_ms = ([\d.]+)", ln)
        if m:
            out.update(steps=int(m.group(1)), avg_verify_rows=float(m.group(2)),
                       max_verify_rows=int(m.group(3)), zero_steps=int(m.group(4)),
                       partial_steps=int(m.group(5)), full_steps=int(m.group(6)),
                       rollback_rows=int(m.group(7)), avg_step_ms=float(m.group(8)))
        m = re.search(r"io-adaptive plans=(\d+) updates=(\d+) avg_k=([\d.]+).*?hi_hit=(\d+) hit=([\d.]+)% miss1=([\d.]+) t_miss=([\d.]+)ms t_base=([\d.]+)ms t_dft=([\d.]+)ms", ln)
        if m:
            out.update(io_avg_k=float(m.group(3)), io_hit_pct=float(m.group(5)),
                       io_miss1_pct=float(m.group(6)), io_t_miss_ms=float(m.group(7)),
                       io_t_base_ms=float(m.group(8)), io_t_dft_ms=float(m.group(9)))
    return out


def set_profile(on):
    if on:
        root("printf '%s' 'LLAMA_MOE_DECODE_SPLIT_PROFILE=1\n' > " + ENV_PATH)
    else:
        root("rm -f " + ENV_PATH)


def run_sequence(name, steps, profile_on, cooldown_on=True):
    set_profile(profile_on)
    sh("am force-stop " + PKG)
    root("rm -f " + RUNTIME_LOG)
    time.sleep(1.5)
    cool_s, temps = cooldown() if cooldown_on else (0.0, read_temps())
    sh("am start -n " + PKG + "/.MainActivity")
    subprocess.run([ADB, "-s", SERIAL, "forward", "tcp:8790", "tcp:8790"])
    ok, st, startup_s = wait_ready()
    rec = {"sequence": name, "profile_on": profile_on, "ready": ok, "status": st,
           "startup_s": startup_s, "cooldown_s": cool_s, "base_temps_mc": temps,
           "steps": []}
    print("SEQ", name, "profile", profile_on, "ready", ok, "startup", startup_s, flush=True)
    if not ok:
        return rec
    for i, prompt_name in enumerate(steps):
        prompt, nt = PROMPTS[prompt_name]
        before = telemetry()
        o = complete(prompt, nt)
        after = telemetry()
        log = root("tail -n 220 " + RUNTIME_LOG)
        rec["steps"].append({
            "idx": i, "prompt": prompt_name,
            "response": o,
            "telemetry_delta": delta(before, after, FLAT_KEYS),
            "prof_delta": delta_prof(before, after),
            "profile_enabled_after": after.get("decode_split_profile_enabled"),
            "log": parse_last_block(log),
        })
        print(" ", i, prompt_name, "tps", o.get("decode_tps_natif"), "ttft", o.get("ttft_ms"),
              "tot", o.get("total_ms"),
              "split", rec["steps"][-1]["telemetry_delta"].get("decode_split_layers_split"),
              "wait_b_ms", round((rec["steps"][-1]["telemetry_delta"].get("decode_split_wait_b_ns") or 0) / 1e6, 1),
              "hidden_ms", round((rec["steps"][-1]["telemetry_delta"].get("decode_split_hidden_ns") or 0) / 1e6, 1),
              flush=True)
    sh("am force-stop " + PKG)
    return rec


def summarize(records):
    out = {}
    for r in records:
        if not r.get("ready"):
            continue
        prof = "on" if r.get("profile_on") else "off"
        for i, st in enumerate(r.get("steps", [])):
            key = f"{r['sequence']}#{i}:{st['prompt']}:prof_{prof}"
            out.setdefault(key, []).append(st)
    summary = {}
    for key, rows in out.items():
        def mean(path):
            vals = []
            for row in rows:
                v = row
                for p in path:
                    v = v.get(p) if isinstance(v, dict) else None
                if isinstance(v, (int, float)):
                    vals.append(v)
            return round(statistics.mean(vals), 3) if vals else None
        summary[key] = {
            "n": len(rows),
            "tps_natif": mean(["response", "decode_tps_natif"]),
            "ttft_ms": mean(["response", "ttft_ms"]),
            "total_ms": mean(["response", "total_ms"]),
            "prompt_tokens": mean(["response", "prompt_tokens"]),
            "completion_tokens": mean(["response", "completion_tokens"]),
            "avg_step_ms": mean(["log", "avg_step_ms"]),
            "acceptance": mean(["log", "acceptance"]),
            "steps": mean(["log", "steps"]),
            "avg_verify_rows": mean(["log", "avg_verify_rows"]),
            "pread_mib": round((mean(["telemetry_delta", "expert_pread_bytes"]) or 0) / 1048576, 1),
            "expert_wait_ms": round((mean(["telemetry_delta", "expert_wait_ns"]) or 0) / 1e6, 1),
            "split_layers": mean(["telemetry_delta", "decode_split_layers_split"]),
            "layers_total": mean(["telemetry_delta", "decode_split_layers_total"]),
            "io_ms": round((mean(["telemetry_delta", "decode_split_io_ns"]) or 0) / 1e6, 1),
            "wait_b_ms": round((mean(["telemetry_delta", "decode_split_wait_b_ns"]) or 0) / 1e6, 1),
            "hidden_ms": round((mean(["telemetry_delta", "decode_split_hidden_ns"]) or 0) / 1e6, 1),
            "prof_a_lock_wait_ms": round((mean(["prof_delta", "a_lock_wait_ns"]) or 0) / 1e6, 2),
            "prof_b_wait_ms": round((mean(["prof_delta", "b_wait_ns"]) or 0) / 1e6, 1),
        }
    return summary


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=r"I:\hexora\hexora-harness\artifacts\p0_timing_sequences_20261230.json")
    ap.add_argument("--sequences", default="P2P2,P1P2,FIBP2,SMSP2,P2P1P2")
    ap.add_argument("--reps", type=int, default=2)
    ap.add_argument("--profile", action="store_true")
    ap.add_argument("--profile-overhead", action="store_true")
    ap.add_argument("--append", action="store_true")
    args = ap.parse_args()
    if not args.append and os.path.exists(args.out):
        os.remove(args.out)
    if os.path.exists(args.out):
        data = json.load(open(args.out, encoding="utf-8"))
    else:
        data = {"meta": {"device": "CPH2747", "prompts": {k: {"max_tokens": v[1], "prompt": v[0]} for k, v in PROMPTS.items()}},
                "runs": []}
    try:
        if args.profile_overhead:
            order = [False, True, True, False]
            for rep, prof in enumerate(order):
                rec = run_sequence("PROFILE_P2P2", ["P2", "P2"], prof)
                rec["rep"] = rep
                data["runs"].append(rec)
                json.dump(data, open(args.out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        else:
            seqs = [s.strip() for s in args.sequences.split(",") if s.strip()]
            for rep in range(args.reps):
                order = seqs if rep % 2 == 0 else list(reversed(seqs))
                for seq in order:
                    if seq == "P2P2": steps = ["P2", "P2"]
                    elif seq == "P1P2": steps = ["P1", "P2"]
                    elif seq == "FIBP2": steps = ["FIB", "P2"]
                    elif seq == "SMSP2": steps = ["SMS", "P2"]
                    elif seq == "P2P1P2": steps = ["P2", "P1", "P2"]
                    rec = run_sequence(seq, steps, args.profile)
                    rec["rep"] = rep
                    data["runs"].append(rec)
                    json.dump(data, open(args.out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    finally:
        root("rm -f " + ENV_PATH)
        sh("am force-stop " + PKG)
    data["summary"] = summarize(data["runs"])
    json.dump(data, open(args.out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("WROTE", args.out)
    for k, v in data["summary"].items():
        print(k, json.dumps(v, ensure_ascii=False))


if __name__ == "__main__":
    main()
