#!/usr/bin/env python3
"""Verifie sur CPH2747 si le GPU Adreno 840 (OpenCL) fonctionne reellement.

Mode teste : HEXORA_OPENCL=1 + HEXORA_HX45=shadow + HEXORA_ALLOC_FNV=off
- sauvegarde puis ecrit files/debug_env.properties
- redemarre com.hexora.harness, attend /qwen/status pret
- envoie P2 via /qwen/complete
- releve logcat (HX39/OpenCL/HX45) + runtime.log
- restaure debug_env.properties puis arrete l'app
"""
import json
import re
import subprocess
import sys
import time
import urllib.request

ADB = r"C:\Program Files\platform-tools\adb.exe"
SERIAL = "3B15BK0067A00000"
TOKEN = open(str(__import__("pathlib").Path(__file__).resolve().parents[1] / ".tmp" / "token.txt"), encoding="utf-8").read().strip()
BASE = "http://127.0.0.1:8790"
PKG = "com.hexora.harness"
ENV_PATH = "/data/user/0/com.hexora.harness/files/debug_env.properties"
LOG_PATH = "/data/user/0/com.hexora.harness/files/models/qwen4-35b-a3b-q40/models/runtime.log"
H = {"X-Hexora-Token": TOKEN, "Content-Type": "application/json"}
MODE = sys.argv[1] if len(sys.argv) > 1 else "shadow"
ENV = f"HEXORA_OPENCL=1\nHEXORA_HX45={MODE}\nHEXORA_ALLOC_FNV=off\n"


def adb(*args, timeout=60):
    p = subprocess.run([ADB, "-s", SERIAL, *args], capture_output=True, timeout=timeout)
    return p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


def root(cmd, timeout=60):
    return adb("shell", "su -mm -c " + json.dumps(cmd, ensure_ascii=False), timeout=timeout)[0]


def read_file(path):
    out = root("cat " + path + " 2>/dev/null")
    return out


def write_file(path, content):
    # base64 pour eviter tout probleme de quoting shell
    import base64
    b64 = base64.b64encode(content.encode("utf-8")).decode("ascii")
    root(f"printf '%s' '{b64}' | base64 -d > {path}")


def wait_ready(limit=90):
    for i in range(limit):
        try:
            r = urllib.request.Request(BASE + "/qwen/status", headers=H)
            with urllib.request.urlopen(r, timeout=5) as x:
                st = x.read().decode("utf-8", "replace")
            line = st.splitlines()[0] if st else ""
            print("status", i, line[:160], flush=True)
            if line.startswith("prêt"):
                return True, line
            if any(k in line for k in ("échec", "empoison", "erreur", "invalide")):
                return False, line
        except Exception as e:
            print("status", i, "ERR", repr(e), flush=True)
        time.sleep(2)
    return False, "timeout"


def main():
    old = read_file(ENV_PATH)
    print("old debug_env.properties:", repr(old))
    adb("logcat", "-c")
    write_file(ENV_PATH, ENV)
    root("rm -f " + LOG_PATH)
    adb("shell", "am", "force-stop", PKG)
    time.sleep(1)
    adb("shell", "am", "start", "-n", PKG + "/.MainActivity")
    adb("forward", "tcp:8790", "tcp:8790")
    ok, line = wait_ready()
    comp = None
    if not ok:
        print("ECHEC moteur:", line)
    else:
        body = json.dumps({"prompt": "Compte de 1 a 20 en francais, separes par des virgules.", "max_tokens": 48}).encode()
        r = urllib.request.Request(BASE + "/qwen/complete", data=body, headers=H, method="POST")
        t0 = time.time()
        with urllib.request.urlopen(r, timeout=180) as x:
            o = json.loads(x.read().decode("utf-8", "replace"))
        comp = {k: o.get(k) for k in ("ok", "completion_tokens", "ttft_ms", "total_ms",
                                      "decode_tps", "decode_tps_natif", "end_to_end_tps")}
        comp["wall_ms"] = round((time.time() - t0) * 1000)
        print("complete walls", comp["wall_ms"], comp)
        print("text", str(o.get("text", ""))[:120].replace("\n", " "))

    logcat, _ = adb("logcat", "-d", timeout=60)
    pat = re.compile(r"HX39|OpenCL|opencl|GPUOpenCL|Adreno|HX45|Vulkan|ggml_opencl")
    hits = [ln for ln in logcat.splitlines() if pat.search(ln)]
    print("--- logcat GPU (filtre) ---")
    for ln in hits[-80:]:
        print(ln)

    rlog = root("tail -n 250 " + LOG_PATH)
    rhits = [ln for ln in rlog.splitlines()
             if any(k in ln for k in ("HX39", "HX45", "opencl", "OpenCL", "direct", "shadow", "rows"))]
    print("--- runtime.log GPU (filtre) ---")
    for ln in rhits[-60:]:
        print(ln)

    # restauration
    if old.strip():
        write_file(ENV_PATH, old)
    else:
        root("rm -f " + ENV_PATH)
    adb("shell", "am", "force-stop", PKG)
    print("restored debug_env.properties; app stopped")

    out = rf"I:\hexora\hexora-harness\artifacts\gpu_opencl_check_{MODE}_20261230.json"
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"mode": MODE, "complete": comp, "old_env": old,
                   "logcat_gpu": hits[-200:], "runtime_gpu": rhits[-120:]}, f,
                  ensure_ascii=False, indent=2)
    print("wrote", out)


if __name__ == "__main__":
    main()
