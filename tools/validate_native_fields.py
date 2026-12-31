#!/usr/bin/env python3
"""Valide sur CPH2747 les nouveaux champs natifs du pont et les compteurs DFlash2.

- efface la propriete systeme debug.mobiinfer.draft_p_min (sinon elle prime sur HEXORA_DRAFT_P_MIN)
- vide runtime.log, redemarre com.hexora.harness
- attend /qwen/status = pret
- envoie P2 puis P1 via /qwen/complete et affiche les champs natifs
- relit runtime.log (p_min, draft steps/acceptance)
"""
import json
import subprocess
import time
import urllib.request

ADB = r"C:\Program Files\platform-tools\adb.exe"
SERIAL = "3B15BK0067A00000"
TOKEN = open(str(__import__("pathlib").Path(__file__).resolve().parents[1] / ".tmp" / "token.txt"), encoding="utf-8").read().strip()
BASE = "http://127.0.0.1:8790"
RUNTIME_LOG = "/data/user/0/com.hexora.harness/files/models/qwen4-35b-a3b-q40/models/runtime.log"
H = {"X-Hexora-Token": TOKEN, "Content-Type": "application/json"}
PROMPTS = [
    ("P2", "Compte de 1 a 30 en francais, separes par des virgules.", 64),
    ("P1", "Explique en une phrase pourquoi le ciel est bleu.", 48),
]


def adb(*args, timeout=60):
    p = subprocess.run([ADB, "-s", SERIAL, *args], capture_output=True, timeout=timeout)
    return p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


def root(cmd):
    return adb("shell", "su -mm -c " + json.dumps(cmd, ensure_ascii=False))


def main():
    root("setprop debug.mobiinfer.draft_p_min ''")
    prop, _ = adb("shell", "getprop", "debug.mobiinfer.draft_p_min")
    print("prop draft_p_min =", repr(prop.strip()))
    root("rm -f " + RUNTIME_LOG)
    adb("shell", "am", "force-stop", "com.hexora.harness")
    time.sleep(1)
    adb("shell", "am", "start", "-n", "com.hexora.harness/.MainActivity")
    adb("forward", "tcp:8790", "tcp:8790")
    ready = False
    for i in range(90):
        try:
            r = urllib.request.Request(BASE + "/qwen/status", headers=H)
            with urllib.request.urlopen(r, timeout=5) as x:
                st = x.read().decode("utf-8", "replace")
            line = st.splitlines()[0] if st else ""
            print("status", i, line[:160], flush=True)
            if line.startswith("prêt") or line.startswith("prêt "):
                ready = True
                break
            if any(k in line for k in ("échec", "empoison", "erreur", "invalide")):
                break
        except Exception as e:
            print("status", i, "ERR", repr(e), flush=True)
        time.sleep(2)
    if not ready:
        raise SystemExit("moteur non pret")

    results = []
    for name, prompt, nt in PROMPTS:
        body = json.dumps({"prompt": prompt, "max_tokens": nt}).encode()
        r = urllib.request.Request(BASE + "/qwen/complete", data=body, headers=H, method="POST")
        t0 = time.time()
        with urllib.request.urlopen(r, timeout=180) as x:
            o = json.loads(x.read().decode("utf-8", "replace"))
        o["wall_ms"] = round((time.time() - t0) * 1000)
        keys = ["ok", "prompt_tokens", "completion_tokens", "content_events", "ttft_ms",
                "decode_ms", "total_ms", "decode_tps", "decode_tps_visibles", "decode_tps_natif",
                "prefill_tps", "prefill_tps_natif", "natif_predicted_n", "natif_prompt_n",
                "end_to_end_tps", "finish_reason", "wall_ms"]
        print(name, json.dumps({k: o.get(k) for k in keys}, ensure_ascii=False), flush=True)
        results.append({"name": name, **{k: o.get(k) for k in keys}})

    log, _ = root("tail -n 400 " + RUNTIME_LOG)
    keep = [ln.strip() for ln in log.splitlines()
            if any(k in ln for k in ("p_min", "env override", "debug override",
                                     "draft acceptance", "draft steps", "statistics     draft"))]
    print("--- runtime.log (extraits) ---")
    for ln in keep[-40:]:
        print(ln)
    out = r"I:\hexora\hexora-harness\artifacts\native_fields_validation_20261230.json"
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"results": results, "runtime_log_excerpt": keep[-80:]}, f, ensure_ascii=False, indent=2)
    print("wrote", out)


if __name__ == "__main__":
    main()
