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
import tempfile
import os
import re
import subprocess
import sys
import time
import urllib.request

ADB = r"C:\Program Files\platform-tools\adb.exe"
SERIAL = os.environ.get("ANDROID_SERIAL", "")  # vide : l'unique appareil branche
RESTART_PAUSE_S = float(os.environ.get("HEXORA_RESTART_PAUSE_S", "0.8"))
APK_PKG = "com.hexora.harness"
def headers():
    with open(os.environ.get("HEXORA_TOKEN_FILE",r"E:\temp\opencode\token.txt"),encoding="utf-8-sig") as f:
        return {"X-Hexora-Token":f.read().strip(),"Content-Type":"application/json"}

BASE = "http://127.0.0.1:8790"
RUNTIME_LOG = "/data/user/0/com.hexora.harness/files/models/qwen4-35b-a3b-q40/models/runtime.log"
PROMPTS = [
    ("Explique en une phrase pourquoi le ciel est bleu.", 48),
    ("Compte de 1 a 30 en francais, separes par des virgules.", 64),
]


def adb(*args, timeout=30, text=True):
    cmd = [ADB, *(["-s", SERIAL] if SERIAL else []), *args]
    p = subprocess.run(cmd, capture_output=True, timeout=timeout, check=True)
    out = p.stdout.decode("utf-8", "replace") if text else p.stdout
    err = p.stderr.decode("utf-8", "replace") if text else p.stderr
    return out, err


def root_shell(cmd, timeout=30):
    out, _ = adb("shell", f"su -mm -c {sh_quote(cmd)}", timeout=timeout)
    return out


def sh_quote(s):
    return "'" + str(s).replace("'", "'\\''") + "'"


def set_prop(pmin):
    if pmin is not None and not re.fullmatch(r"(?:0(?:[.]\d+)?|1(?:[.]0+)?)",pmin):
        raise ValueError("p_min outside [0,1]")
    if pmin is None:
        root_shell("setprop debug.mobiinfer.draft_p_min ''")
    else:
        root_shell(f"setprop debug.mobiinfer.draft_p_min {pmin}")


def restart_app():
    adb("shell", "am", "force-stop", APK_PKG)
    time.sleep(RESTART_PAUSE_S)
    adb("shell", "am", "start", "-n", f"{APK_PKG}/.MainActivity")
    adb("forward", "tcp:8790", "tcp:8790")


def get_status():
    try:
        r = urllib.request.Request(BASE + "/qwen/status", headers=headers())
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
    r = urllib.request.Request(BASE + "/qwen/complete", data=body, headers=headers(), method="POST")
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
        if before_bytes is None or len(out)<before_bytes:
            return {"error":"runtime.log rotated or missing baseline"}
        chunk = out[before_bytes:]
        acc = [float(x) for x in re.findall(r"draft acceptance = ([0-9.]+)", chunk)]
        acc_gen = [(int(a), int(b)) for a, b in re.findall(r"draft acceptance = [0-9.]+ \(\s*(\d+) accepted /\s*(\d+) generated\)", chunk)]
        pmin = re.findall(r"HXQ40 .*?effective_p_min=([0-9.]+)", chunk)
        if not pmin:pmin = re.findall(r"\bp_min=([0-9.]+)", chunk)
        tps_timing = [float(x) for x in re.findall(r"(?<!prompt )eval time =.*?([0-9.]+) tokens per second", chunk)]
        return {
            "draft_acceptance": acc,
            "draft_accepted_generated": acc_gen,
            "p_min_seen": sorted(set(pmin)),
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


def startup_chunk(old, new):
    """Partie du journal ecrite par ce demarrage. Le moteur recree runtime.log a chaque lancement ;
    un contenu inchange signifie qu'il n'a encore rien ecrit."""
    return new[len(old):] if new.startswith(old) else new


def token_rates(answer, server):
    """Debit en jetons, a cote du compteur d'evenements du pont : (N-1) jetons entre premier et dernier."""
    n, total, ttft = (answer.get(k) for k in ("completion_tokens", "total_ms", "ttft_ms"))
    span = total - ttft if total is not None and ttft is not None else 0
    timings = server.get("eval_tps_timing") or []
    return {
        "content_events": answer.get("content_events"),
        "token_tps": round((n - 1) * 1000 / span, 2) if n and n > 1 and span > 0 else None,
        # Compteur du moteur (N jetons, pas N-1). Plusieurs lignes : une autre requete s'est intercalee.
        "server_tps": timings[0] if len(timings) == 1 else None,
    }


def p_min_values(chunk):
    seen = re.findall(r"HXQ40 .*?effective_p_min=([0-9.]+)", chunk)
    return sorted(set(seen or re.findall(r"\bp_min=([0-9]+(?:\.[0-9]+)?)", chunk)))


def runtime_log():
    try:
        return root_shell(f"cat {RUNTIME_LOG}", timeout=15)
    except Exception:
        return ""


def runtime_log_len():
    try:
        return len(root_shell(f"cat {RUNTIME_LOG}", timeout=15))
    except Exception:
        return None

def checkpoint(path,results):
    # Reject corrupt history before starting a run. Publish only a complete JSON document.
    tmp=None
    try:
        with tempfile.NamedTemporaryFile(mode="w",encoding="utf-8",dir=os.path.dirname(os.path.abspath(path)),delete=False) as f:
            tmp=f.name
            json.dump(results,f,indent=2,allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp,path)
        tmp=None
    finally:
        if tmp is not None:os.unlink(tmp)

def main():
    out_path = sys.argv[1] if len(sys.argv) > 1 else r"E:\temp\opencode\pmin_sweep_results.json"
    reps = int(sys.argv[2]) if len(sys.argv) > 2 else 3
    # "natif" (ou vide) : aucune surcharge, le moteur choisit son seuil.
    pmins = sys.argv[3].split(",") if len(sys.argv) > 3 else ["0.00", "0.55", "0.65", "0.75", "0.80", "0.85", "0.90", "0.95", "0.98"]
    results = []
    if os.path.exists(out_path):
        with open(out_path,encoding="utf-8") as history:
            results=json.load(history)
        if not isinstance(results,list):raise ValueError("invalid results history")
    if reps<1:raise ValueError("repetitions")
    try:
        unlocked=adb("shell","cmd","user","is-user-unlocked","0")[0].strip()=="true"
    except subprocess.CalledProcessError:
        unlocked=adb("shell","am","get-started-user-state","0")[0].strip()=="RUNNING_UNLOCKED"
    if not unlocked:
        raise RuntimeError("CPH2747 verrouillé ou état utilisateur inconnu")
    previous=root_shell("getprop debug.mobiinfer.draft_p_min").strip()
    if previous and not re.fullmatch(r"(?:0(?:[.]\d+)?|1(?:[.]0+)?)",previous):
        raise ValueError("Unexpected original draft property, leaving phone unchanged")
    try:
        for pmin in pmins:
            native = pmin.strip().lower() in ("", "natif")
            set_prop(None if native else pmin)
            for rep in range(1, reps + 1):
                rec = {"pmin": pmin, "rep": rep, "time": time.strftime("%Y-%m-%d %H:%M:%S")}
                previous_log=runtime_log()
                restart_app()
                ok, first = wait_ready()
                rec["ready"] = ok
                rec["status_first"] = first
                if not ok:
                    rec["mem_note"] = sample_note()
                    rec["runtime_tail"] = startup_chunk(previous_log, runtime_log())[-1500:]
                    results.append(rec)
                    checkpoint(out_path,results)
                    print("SWEEP", pmin, rep, "NOT_READY", first, flush=True)
                    continue
                # petite stabilisation apres le warmup de controle
                time.sleep(1)
                before = runtime_log_len()
                seen=p_min_values(startup_chunk(previous_log, runtime_log()))
                prompts = []
                for prompt, mt in PROMPTS:
                    prompt_start = runtime_log_len()
                    o = complete(prompt, mt)
                    rates = token_rates(o, parse_runtime_acceptance(prompt_start))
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
                        **rates,
                    })
                rec["prompts"] = prompts
                rec.update(parse_runtime_acceptance(before))
                seen=seen or rec.get("p_min_seen",[])
                rec["p_min_seen"]=seen
                # Pour le seuil natif il n'y a pas de valeur demandee : p_min_seen donne celle retenue.
                rec["p_min_confirmed"]=None if native else bool(seen) and all(abs(float(v)-float(pmin))<=1e-6 for v in seen)
                rec["mem_note"] = sample_note()
                results.append(rec)
                checkpoint(out_path,results)
                print("SWEEP", pmin, rep, "tps=", [p.get("decode_tps") for p in prompts],
                      "acc=", rec.get("draft_acceptance"), "pmin_seen=", rec.get("p_min_seen"), flush=True)
    finally:
        set_prop(previous or None)
    print("SWEEP DONE", out_path, "records=", len(results), flush=True)


if __name__ == "__main__":
    main()
