#!/usr/bin/env python3
"""Balayage reproductible de draft_p_min sur CPH2747 (Qwen4 / MobiInfer).

Pour chaque p_min et chaque repetition :
- force-stop + relance de com.hexora.harness, attend /qwen/status == prêt ;
- envoie 2 prompts fixes (48 puis 64 jetons) via /qwen/complete ;
- releve decode_tps, ttft_ms, total_ms, acceptation du draft (runtime.log),
  thermique, MemAvailable et ION/GPU quand accessible.
Ecrit un JSON incremental dans le chemin passe en argument.
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

ADB = r"C:\Program Files\platform-tools\adb.exe"
SERIAL = "3B15BK0067A00000"
APK_PKG = "com.hexora.harness"
TOK = open(str(__import__("pathlib").Path(__file__).resolve().parents[1] / ".tmp" / "token.txt")).read().strip()
H = {"X-Hexora-Token": TOK, "Content-Type": "application/json"}
BASE = "http://127.0.0.1:8790"
RUNTIME_LOG = "/data/user/0/com.hexora.harness/files/models/qwen4-35b-a3b-q40/models/runtime.log"
PROMPTS = [
    ("Explique en une phrase pourquoi le ciel est bleu.", 48),
    ("Compte de 1 a 30 en francais, separes par des virgules.", 64),
]


def adb(*args, timeout=30, text=True):
    cmd = [ADB, "-s", SERIAL, *args]
    p = subprocess.run(cmd, capture_output=True, timeout=timeout)
    out = p.stdout.decode("utf-8", "replace") if text else p.stdout
    err = p.stderr.decode("utf-8", "replace") if text else p.stderr
    return out, err


def root_shell(cmd, timeout=30):
    out, _ = adb("shell", f"su -mm -c {sh_quote(cmd)}", timeout=timeout)
    return out


def sh_quote(s):
    return "'" + str(s).replace("'", "'\\''") + "'"


def set_prop(pmin):
    if pmin is None:
        root_shell("setprop debug.mobiinfer.draft_p_min ''")
    else:
        root_shell(f"setprop debug.mobiinfer.draft_p_min {pmin}")


def restart_app():
    adb("shell", "am", "force-stop", APK_PKG)
    time.sleep(0.8)
    adb("shell", "am", "start", "-n", f"{APK_PKG}/.MainActivity")
    adb("forward", "tcp:8790", "tcp:8790")


def get_status():
    try:
        r = urllib.request.Request(BASE + "/qwen/status", headers=H)
        with urllib.request.urlopen(r, timeout=10) as x:
            return x.read().decode("utf-8", "replace")
    except Exception as e:
        return f"ERR {e}"


def wait_ready(limit=45):
    last = ""
    for _ in range(limit):
        st = get_status()
        last = st.splitlines()[0] if st else ""
        if last.startswith("prêt"):
            return True, last
        if any(last.startswith(k) for k in ("échec", "empoisonne", "erreur", "modèle invalide")):
            return False, last
        time.sleep(1)
    return False, last or "timeout"


def complete(prompt, max_tokens):
    body = json.dumps({"prompt": prompt, "max_tokens": max_tokens}).encode()
    r = urllib.request.Request(BASE + "/qwen/complete", data=body, headers=H, method="POST")
    t0 = time.time()
    try:
        with urllib.request.urlopen(r, timeout=120) as x:
            o = json.loads(x.read().decode("utf-8", "replace"))
        o["wall_ms"] = round((time.time() - t0) * 1000)
        return o
    except Exception as e:
        return {"ok": False, "error": repr(e), "wall_ms": round((time.time() - t0) * 1000)}


def parse_runtime_acceptance(before_bytes):
    try:
        out = root_shell(f"cat {RUNTIME_LOG}", timeout=15)
        chunk = out[before_bytes:] if before_bytes and len(out) > before_bytes else out
        acc = [float(x) for x in re.findall(r"draft acceptance = ([0-9.]+)", chunk)]
        acc_gen = [(int(a), int(b)) for a, b in re.findall(r"draft acceptance = [0-9.]+ \(\s*(\d+) accepted /\s*(\d+) generated\)", chunk)]
        pmin = re.findall(r"p_min=([0-9.]+)", chunk)
        evals = [float(x) for x in re.findall(r"eval time = .*?\(\s*[0-9.]+ tokens per second\)", chunk)] if False else []
        tps_timing = [float(x) for x in re.findall(r"eval time =.*?([0-9.]+) tokens per second", chunk)]
        return {
            "draft_acceptance": acc,
            "draft_accepted_generated": acc_gen,
            "p_min_seen": pmin[:1],
            "eval_tps_timing": tps_timing,
            "runtime_log_len": len(out),
        }
    except Exception as e:
        return {"error": repr(e)}


def sample_note():
    try:
        out = root_shell("cat /proc/meminfo | grep -E 'MemAvailable|MemFree|SwapTotal|SwapFree'; cat /proc/swaps 2>/dev/null; dumpsys power | grep -E 'mCurrentThermalStatus' | head -2", timeout=15)
        return out.strip()
    except Exception as e:
        return f"ERR {e}"


def runtime_log_len():
    try:
        return len(root_shell(f"cat {RUNTIME_LOG}", timeout=15))
    except Exception:
        return 0


def main():
    out_path = sys.argv[1] if len(sys.argv) > 1 else str(__import__("pathlib").Path(__file__).resolve().parents[1] / ".tmp" / "pmin_sweep_results.json")
    reps = int(sys.argv[2]) if len(sys.argv) > 2 else 3
    pmins = sys.argv[3].split(",") if len(sys.argv) > 3 else ["0.00", "0.55", "0.65", "0.75", "0.80", "0.85", "0.90", "0.95", "0.98"]
    results = []
    if os.path.exists(out_path):
        try:
            results = json.load(open(out_path, encoding="utf-8"))
        except Exception:
            results = []
    for pmin in pmins:
        set_prop(pmin)
        for rep in range(1, reps + 1):
            rec = {"pmin": pmin, "rep": rep, "time": time.strftime("%Y-%m-%d %H:%M:%S")}
            restart_app()
            ok, first = wait_ready()
            rec["ready"] = ok
            rec["status_first"] = first
            if not ok:
                results.append(rec)
                json.dump(results, open(out_path, "w", encoding="utf-8"), indent=2)
                print("SWEEP", pmin, rep, "NOT_READY", first, flush=True)
                continue
            # petite stabilisation apres le warmup de controle
            time.sleep(1)
            before = runtime_log_len()
            prompts = []
            for prompt, mt in PROMPTS:
                o = complete(prompt, mt)
                prompts.append({
                    "max_tokens": mt,
                    "ok": o.get("ok"),
                    "completion_tokens": o.get("completion_tokens"),
                    "ttft_ms": o.get("ttft_ms"),
                    "decode_tps": o.get("decode_tps"),
                    "total_ms": o.get("total_ms"),
                    "wall_ms": o.get("wall_ms"),
                    "text": (o.get("text") or "")[:60],
                    "error": o.get("error"),
                })
            rec["prompts"] = prompts
            rec.update(parse_runtime_acceptance(before))
            rec["mem_note"] = sample_note()
            results.append(rec)
            json.dump(results, open(out_path, "w", encoding="utf-8"), indent=2)
            print("SWEEP", pmin, rep, "tps=", [p.get("decode_tps") for p in prompts],
                  "acc=", rec.get("draft_acceptance"), "pmin_seen=", rec.get("p_min_seen"), flush=True)
    set_prop(None)
    print("SWEEP DONE", out_path, "records=", len(results), flush=True)


if __name__ == "__main__":
    main()
