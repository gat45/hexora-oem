#!/usr/bin/env python3
"""Probe prompt-order effects for draft_p_min on CPH2747 (P1/P2)."""
import json, os, re, subprocess, sys, time, urllib.request

ADB = r"C:\Program Files\platform-tools\adb.exe"
SERIAL = "3B15BK0067A00000"
TOK = open(str(__import__("pathlib").Path(__file__).resolve().parents[1] / ".tmp" / "token.txt")).read().strip()
H = {"X-Hexora-Token": TOK, "Content-Type": "application/json"}
BASE = "http://127.0.0.1:8790"
RUNTIME = "/data/user/0/com.hexora.harness/files/models/qwen4-35b-a3b-q40/models/runtime.log"
P1 = ("Explique en une phrase pourquoi le ciel est bleu.", 48)
P2 = ("Compte de 1 a 30 en francais, separes par des virgules.", 64)

def adb(*args, timeout=30):
    p = subprocess.run([ADB, "-s", SERIAL, *args], capture_output=True, timeout=timeout)
    return p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")

def root(cmd):
    q = "'" + str(cmd).replace("'", "'\\''") + "'"
    return adb("shell", f"su -mm -c {q}")[0]

def set_prop(v):
    root(f"setprop debug.mobiinfer.draft_p_min {v}")

def restart():
    adb("shell", "am", "force-stop", "com.hexora.harness")
    time.sleep(0.8)
    adb("shell", "am", "start", "-n", "com.hexora.harness/.MainActivity")
    adb("forward", "tcp:8790", "tcp:8790")
    for _ in range(60):
        try:
            r = urllib.request.Request(BASE + "/qwen/status", headers=H)
            with urllib.request.urlopen(r, timeout=8) as x:
                s = x.read().decode("utf-8", "replace").splitlines()[0]
            if "OK" in s and "8080" in s and "chec" not in s:
                return True, s
            if any(k in s for k in ("chec", "empoisonne", "erreur", "invalide")):
                return False, s
        except Exception:
            pass
        time.sleep(1)
    return False, "timeout"

def complete(prompt, mt):
    body = json.dumps({"prompt": prompt, "max_tokens": mt}).encode()
    req = urllib.request.Request(BASE + "/qwen/complete", data=body, headers=H, method="POST")
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=180) as x:
            o = json.loads(x.read().decode("utf-8", "replace"))
        o["wall_ms"] = round((time.time() - t0) * 1000)
        return o
    except Exception as e:
        return {"ok": False, "error": repr(e), "wall_ms": round((time.time() - t0) * 1000)}

def log_len():
    try:
        return int(root(f"wc -c < {RUNTIME}").strip() or 0)
    except Exception:
        return 0

def parse_tail(before):
    try:
        txt = root(f"cat {RUNTIME}")
    except Exception:
        return []
    new = txt[before:] if before and len(txt) > before else txt
    acc = [float(x) for x in re.findall(r"draft acceptance = ([0-9.]+)", new)]
    gen = [(int(a), int(b)) for a, b in re.findall(r"draft acceptance = [0-9.]+ \(\s*(\d+) accepted /\s*(\d+) generated\)", new)]
    pmin = re.findall(r"p_min=([0-9.]+)", new)
    return {"acc": acc, "acc_gen": gen, "pmin_seen": pmin[:2],
            "nmax": re.findall(r"n_max=([0-9]+)", new)[:2],
            "nmin": re.findall(r"n_min=([0-9]+)", new)[:2]}

def run_sequence(pmin, name, seq):
    rec = {"pmin": pmin, "seq": name, "time": time.strftime("%Y-%m-%d %H:%M:%S")}
    set_prop(pmin)
    ok, st = restart()
    rec["ready"] = ok; rec["status"] = st
    if not ok:
        return rec
    time.sleep(1)
    out = []
    for label in seq:
        prompt, mt = P1 if label == "P1" else P2
        before = log_len()
        o = complete(prompt, mt)
        stats = parse_tail(before)
        out.append({"label": label, "max_tokens": mt,
                    "ok": o.get("ok"), "completion_tokens": o.get("completion_tokens"),
                    "content_events": o.get("content_events"),
                    "decode_tps": o.get("decode_tps"), "ttft_ms": o.get("ttft_ms"),
                    "total_ms": o.get("total_ms"), "wall_ms": o.get("wall_ms"),
                    "finish": o.get("finish_reason"), "error": o.get("error"),
                    "text": (o.get("text") or "")[:80], "dflash": stats})
    rec["prompts"] = out
    return rec

def main():
    out = sys.argv[1] if len(sys.argv) > 1 else r"I:\hexora\hexora-harness\artifacts\order_probe_20261230.json"
    pmins = sys.argv[2].split(",") if len(sys.argv) > 2 else ["0.30", "0.65", "0.90"]
    seqs = [("P1>P2", ["P1", "P2"]), ("P2>P1", ["P2", "P1"]),
            ("P1>P1", ["P1", "P1"]), ("P2>P2", ["P2", "P2"])]
    results = []
    if os.path.exists(out):
        try: results = json.load(open(out, encoding="utf-8"))
        except Exception: results = []
    try:
        for pmin in pmins:
            for name, seq in seqs:
                r = run_sequence(pmin, name, seq)
                results.append(r)
                json.dump(results, open(out, "w", encoding="utf-8"), indent=2)
                ps = r.get("prompts", [])
                print("PROBE", pmin, name, "ready", r.get("ready"),
                      [(p["label"], p.get("decode_tps"), p.get("completion_tokens"), p.get("content_events"),
                        p.get("ttft_ms"), p.get("total_ms"), p.get("dflash", {}).get("acc_gen")) for p in ps],
                      flush=True)
    finally:
        set_prop("")
        print("DONE", out, flush=True)

if __name__ == "__main__":
    main()
