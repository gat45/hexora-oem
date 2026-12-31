#!/usr/bin/env python3
"""Matrice complete GPU/HTP sur CPH2747 (aucun kill de processus externe).

Isole l'effet des restrictions HX45 (prefetch/refresh/pools/overlap desactives)
de l'effet GPU lui-meme :
- control    : HTP seul, optimisations natives
- restricted : HTP seul + memes env de restrictions que les modes HX45
- shadow     : restrictions + HEXORA_OPENCL=1 + HX45=shadow (GPU calcule en plus)
- mix62      : restrictions + HEXORA_OPENCL=1 + HX45=mix62 (GPU remplace 2/8 experts couche 0)

Ordre ABBA sur 2 repetitions, prompt P2 64 jetons, p_min=0.65.
Restaure debug_env.properties et arrete l'app a la fin.
"""
import json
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
PROMPT = "Compte de 1 a 30 en francais, separes par des virgules."
MAXTOK = 64

RESTRICT = (
    "LLAMA_MOE_GLOBAL_POOL=0\n"
    "LLAMA_MOE_CHUNK_POOL_SHARE_SLOTS=0\n"
    "LLAMA_MOE_GLOBAL_SPARE_SLOTS=0\n"
    "LLAMA_MOE_MATMUL_SPLIT=0\n"
    "LLAMA_MOE_DSP_SLOT_MAP_STAGE2=0\n"
    "LLAMA_MOE_DECODE_SPLIT_OVERLAP=0\n"
    "LLAMA_MOE_SHARED_PF_DEC_POOL=0\n"
    "LLAMA_MOE_LOOKAHEAD_PREFETCH=0\n"
    "LLAMA_MOE_PREFETCH_REFRESH=0\n"
)
ENVS = {
    "control": "",
    "restricted": RESTRICT,
    "shadow": RESTRICT + "HEXORA_OPENCL=1\nHEXORA_HX45=shadow\nHEXORA_ALLOC_FNV=off\n",
    "mix62": RESTRICT + "HEXORA_OPENCL=1\nHEXORA_HX45=mix62\nHEXORA_ALLOC_FNV=off\n",
}
ORDER = ["control", "restricted", "shadow", "mix62", "mix62", "shadow", "restricted", "control"]


def adb(*args, timeout=90):
    p = subprocess.run([ADB, "-s", SERIAL, *args], capture_output=True, timeout=timeout)
    return p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


def root(cmd, timeout=90):
    return adb("shell", "su -mm -c " + json.dumps(cmd, ensure_ascii=False), timeout=timeout)[0]


def write_file(path, content):
    import base64
    b64 = base64.b64encode(content.encode("utf-8")).decode("ascii")
    root(f"printf '%s' '{b64}' | base64 -d > {path}")


def read_file(path):
    return root("cat " + path + " 2>/dev/null")


def wait_ready(limit=90):
    for i in range(limit):
        try:
            r = urllib.request.Request(BASE + "/qwen/status", headers=H)
            with urllib.request.urlopen(r, timeout=5) as x:
                st = x.read().decode("utf-8", "replace")
            line = st.splitlines()[0] if st else ""
            if line.startswith("prêt"):
                return True, line
            if any(k in line for k in ("échec", "empoison", "erreur", "invalide")):
                return False, line
        except Exception:
            pass
        time.sleep(2)
    return False, "timeout"


def main():
    old = read_file(ENV_PATH)
    results = []
    for idx, mode in enumerate(ORDER):
        print(f"=== RUN {idx+1}/{len(ORDER)} mode={mode} ===", flush=True)
        if ENVS[mode]:
            write_file(ENV_PATH, ENVS[mode])
        else:
            root("rm -f " + ENV_PATH)
        adb("logcat", "-c")
        root("rm -f " + RUNTIME_LOG)
        adb("shell", "am", "force-stop", PKG)
        time.sleep(1)
        adb("shell", "am", "start", "-n", PKG + "/.MainActivity")
        adb("forward", "tcp:8790", "tcp:8790")
        ok, line = wait_ready()
        rec = {"idx": idx, "mode": mode, "ready": ok, "status": line}
        if ok:
            body = json.dumps({"prompt": PROMPT, "max_tokens": MAXTOK}).encode()
            r = urllib.request.Request(BASE + "/qwen/complete", data=body, headers=H, method="POST")
            t0 = time.time()
            try:
                with urllib.request.urlopen(r, timeout=180) as x:
                    o = json.loads(x.read().decode("utf-8", "replace"))
                rec.update({k: o.get(k) for k in (
                    "ok", "completion_tokens", "content_events", "ttft_ms", "decode_ms",
                    "total_ms", "decode_tps", "decode_tps_natif", "prefill_tps_natif",
                    "end_to_end_tps", "finish_reason")})
                rec["wall_ms"] = round((time.time() - t0) * 1000)
                rec["text_head"] = str(o.get("text", ""))[:80]
            except Exception as e:
                rec["error"] = repr(e)
        logcat, _ = adb("logcat", "-d", timeout=60)
        rec["hx47_graph"] = sum("HX47 graph" in ln for ln in logcat.splitlines())
        rec["hx47_joined"] = sum("HX47 joined" in ln for ln in logcat.splitlines())
        rec["hx45_shadow"] = sum("HX45 shadow" in ln for ln in logcat.splitlines())
        rec["hx45_callback"] = sum("HX45 callback" in ln for ln in logcat.splitlines())
        rec["fatal"] = sum(("Fatal signal" in ln or "SIGSEGV" in ln) for ln in logcat.splitlines())
        rlog = root("tail -n 120 " + RUNTIME_LOG)
        rec["log"] = rlog[-4000:]
        print(json.dumps({k: rec.get(k) for k in (
            "idx", "mode", "ready", "ok", "completion_tokens", "ttft_ms", "total_ms",
            "decode_tps_natif", "end_to_end_tps", "hx47_joined", "hx45_shadow", "fatal")},
            ensure_ascii=False), flush=True)
        results.append(rec)

    if old.strip():
        write_file(ENV_PATH, old)
    else:
        root("rm -f " + ENV_PATH)
    adb("shell", "am", "force-stop", PKG)
    out = r"I:\hexora\hexora-harness\artifacts\gpu_matrix_20261230.json"
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"order": ORDER, "prompt": PROMPT, "max_tokens": MAXTOK,
                   "envs": ENVS, "results": results, "old_env": old}, f,
                  ensure_ascii=False, indent=2)
    print("wrote", out, "restored env; app stopped", flush=True)


if __name__ == "__main__":
    main()
