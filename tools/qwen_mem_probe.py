#!/usr/bin/env python3
"""Sonde memoire/thermique/frequences pendant une generation Qwen4 (CPH2747).

Lance une generation 256 jetons via /qwen/complete et echantillonne a intervalle
regulier : MemAvailable, dumpsys meminfo (ION/GPU/CMA/PSS), swaps, CPU freqs,
thermique. Lecture seule, aucun reglage systeme modifie.
"""
import json
import re
import subprocess
import threading
import time
import urllib.request

ADB = r"C:\Program Files\platform-tools\adb.exe"
SERIAL = "3B15BK0067A00000"
TOK = open(str(__import__("pathlib").Path(__file__).resolve().parents[1] / ".tmp" / "token.txt")).read().strip()
H = {"X-Hexora-Token": TOK, "Content-Type": "application/json"}
BASE = "http://127.0.0.1:8790"


def adb_shell(cmd, timeout=15, root=False):
    if root:
        args = [ADB, "-s", SERIAL, "shell", "su -mm -c '" + str(cmd).replace("'", "'\\''") + "'"]
    else:
        args = [ADB, "-s", SERIAL, "shell", cmd]
    try:
        p = subprocess.run(args, capture_output=True, timeout=timeout)
        return p.stdout.decode("utf-8", "replace")
    except Exception as e:
        return f"ERR {e}"


def read_meminfo():
    out = adb_shell("cat /proc/meminfo", root=True)
    d = {}
    for k in ("MemTotal", "MemFree", "MemAvailable", "Cached", "SwapTotal", "SwapFree", "Shmem"):
        m = re.search(rf"^{k}:\s+(\d+)", out, re.M)
        if m:
            d[k] = int(m.group(1))
    return d


def dumpsys_meminfo():
    out = adb_shell("dumpsys meminfo com.hexora.harness")
    res = {}
    for key in ("TOTAL PSS", "TOTAL RSS", "TOTAL", "Java Heap", "Native Heap", "Graphics"):
        m = re.search(rf"{re.escape(key)}:\s+([0-9,]+)", out)
        if m:
            res[key] = int(m.group(1).replace(",", ""))
    if not res and out.strip():
        res["raw_head"] = out.strip()[:300]
    return res


def global_meminfo_summary():
    out = adb_shell("dumpsys meminfo")
    res = {}
    for pat in (r"IonTotalCache:\s+(\d+)\s*kB", r"IonUsed:\s+(\d+)\s*kB", r"ION cache:\s*(\d+)", r"ION used:\s*(\d+)",
                r"GPU used:\s*(\d+)", r"CMA free:\s*(\d+)", r"Total RAM:\s*([0-9,]+)K", r"Free RAM:\s*([0-9,]+)K",
                r"Used RAM:\s*([0-9,]+)K", r"Lost RAM:\s*([0-9,]+)K"):
        m = re.search(pat, out, re.I)
        if m:
            res[pat.split(":")[0].split("\\")[0]] = int(m.group(1).replace(",", ""))
    # lines contenant ION/GPU/CMA
    lines = [l.strip() for l in out.splitlines() if re.search(r"\bION\b|\bGPU\b|CMA", l, re.I)]
    res["lines"] = lines[:12]
    return res


def samples():
    mem = read_meminfo()
    pm = dumpsys_meminfo()
    glob = global_meminfo_summary()
    swaps = adb_shell("cat /proc/swaps", root=True).strip().splitlines()[:4]
    cpu = {}
    for i in range(8):
        v = adb_shell(f"cat /sys/devices/system/cpu/cpu{i}/cpufreq/scaling_cur_freq 2>/dev/null").strip()
        if v.isdigit():
            cpu[f"cpu{i}"] = int(v)
    thermal = adb_shell("dumpsys power | grep -E 'mCurrentThermalStatus|mThermalHeadroom'").strip()
    zones = {}
    for i in range(6):
        t = adb_shell(f"cat /sys/class/thermal/thermal_zone{i}/temp 2>/dev/null").strip()
        ty = adb_shell(f"cat /sys/class/thermal/thermal_zone{i}/type 2>/dev/null").strip()
        if t.lstrip("-").isdigit():
            zones[ty or f"zone{i}"] = int(t)
    return {"t": time.time(), "meminfo": mem, "process": pm, "global": glob, "swaps": swaps,
            "cpu_khz": cpu, "thermal": thermal, "zones": zones}


def main():
    out = {"before": samples(), "during": []}
    done = {"ok": False}

    def gen():
        body = json.dumps({
            "prompt": "Redige un paragraphe de 256 jetons sur le fonctionnement d'un moteur MoE sur NPU.",
            "max_tokens": 128,
        }).encode()
        r = urllib.request.Request(BASE + "/qwen/complete", data=body, headers=H, method="POST")
        t0 = time.time()
        try:
            with urllib.request.urlopen(r, timeout=180) as x:
                o = json.loads(x.read().decode("utf-8", "replace"))
            out["generation"] = {k: o.get(k) for k in ("ok", "completion_tokens", "ttft_ms", "decode_tps", "total_ms", "error")}
            out["generation"]["wall_ms"] = round((time.time() - t0) * 1000)
        except Exception as e:
            out["generation"] = {"ok": False, "error": repr(e)}
        done["ok"] = True

    th = threading.Thread(target=gen)
    th.start()
    while not done["ok"]:
        out["during"].append(samples())
        time.sleep(1.5)
    th.join()
    out["after"] = samples()
    path = str(__import__("pathlib").Path(__file__).resolve().parents[1] / ".tmp" / "qwen_mem_probe.json")
    json.dump(out, open(path, "w", encoding="utf-8"), indent=2)
    print("WROTE", path, "samples=", len(out["during"]), "gen=", out.get("generation"))
    print("MEM_BEFORE", out["before"]["meminfo"])
    print("GLOBAL_BEFORE", {k: v for k, v in out["before"]["global"].items() if k != "lines"})
    print("MEM_AFTER", out["after"]["meminfo"])
    print("GLOBAL_AFTER", {k: v for k, v in out["after"]["global"].items() if k != "lines"})
    print("THERMAL_BEFORE", out["before"]["thermal"])
    print("CPU_BEFORE", out["before"]["cpu_khz"])
    print("CPU_AFTER", out["after"]["cpu_khz"])


if __name__ == "__main__":
    main()
