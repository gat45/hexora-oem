"""Clean efficiency A/B for HX54: no HX54/route/pager traces, cold app per cell."""
import argparse, json, shlex, subprocess, sys, time, urllib.request, urllib.error
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import cache_oracle as co

PKG = co.PKG
ENV = co.ENV
RUNTIME = co.RUNTIME
P4 = co.PROMPTS[4]
BASE_RUNTIME = {"cache_slots": 132, "prefetch": 0, "refresh": 0, "ready": 1,
                "shared_pf_dec_pool": False, "prefill_dec_ram_hit": False}
DROP = {"HEXORA_ROUTE_TRACE", "HEXORA_HX47_TRACE_FILE", "HEXORA_PAGER_TRACE",
        "LLAMA_MOE_CHUNK_TRACE"}

VARIANTS = {
    "t0_nodraft": {"env": {"HEXORA_NO_PROPOSALS": "1"}, "runtime": {}},
    "fixed1": {"env": {"LLAMA_SPEC_IO_ADAPTIVE": "0", "LLAMA_SPEC_FIXED_PLAN": "1"}, "runtime": {}},
    "n6_p030": {"env": {"LLAMA_SPEC_IO_ADAPTIVE": "0", "LLAMA_SPEC_ADAPTIVE": "0", "HEXORA_DRAFT_P_MIN": "0.30"},
                "runtime": {"spec_io_adaptive": False, "draft_n_max": 6, "draft_p_min": 0.30}},
    "n6_p000": {"env": {"LLAMA_SPEC_IO_ADAPTIVE": "0", "LLAMA_SPEC_ADAPTIVE": "0", "HEXORA_DRAFT_P_MIN": "0.0"},
                "runtime": {"spec_io_adaptive": False, "draft_n_max": 6, "draft_p_min": 0.0}},
    "io_adapt_p065": {"env": {"LLAMA_SPEC_DEPTH_MODE": "io", "LLAMA_SPEC_FIXED_PLAN": "0", "LLAMA_SPEC_IO_ADAPTIVE": "1", "LLAMA_SPEC_ADAPTIVE": "1", "HEXORA_DRAFT_P_MIN": "0.65"},
                      "runtime": {"spec_io_adaptive": True, "draft_n_max": 6, "draft_p_min": 0.65}},
}


# Keep the historical matrix unchanged unless explicitly requested.
DEFAULT_VARIANTS = ",".join(VARIANTS)
VARIANTS["static658_p065"] = {
    "env": {**VARIANTS["io_adapt_p065"]["env"], "LLAMA_SPEC_DEPTH_MODE": "auto"},
    "runtime": dict(VARIANTS["io_adapt_p065"]["runtime"]),
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--adb", default=r"C:\Program Files\platform-tools\adb.exe")
    ap.add_argument("--serial", default="3B15BK0067A00000")
    ap.add_argument("--token-file", default=r"E:\temp\opencode\token.txt")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--n-predict", type=int, default=64)
    ap.add_argument("--reps", type=int, default=2)
    ap.add_argument("--prompt-index", type=int, default=4)
    ap.add_argument("--no-warmup", action="store_true")
    ap.add_argument("--variants", default=DEFAULT_VARIANTS)
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    token = Path(args.token_file).read_text().strip()
    adb = [args.adb, "-s", args.serial]

    def restart_server():
        for c in (['kill-server'], ['start-server']):
            try:
                subprocess.run([args.adb] + c, stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
            except Exception:
                pass
        time.sleep(0.8)

    def raw(cmd, data=None, timeout=120, check=True):
        last = None
        for attempt in range(6):
            try:
                if data is None:
                    return subprocess.run(adb + cmd, stdin=subprocess.DEVNULL, capture_output=True,
                                          timeout=timeout, check=check).stdout
                return subprocess.run(adb + cmd, input=data, capture_output=True,
                                      timeout=timeout, check=check).stdout
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as e:
                last = e
                err = getattr(e, 'stderr', b'') or b''
                rc = getattr(e, 'returncode', None)
                if co.is_adb_crash(rc, err) or co.is_adb_transport_error(err):
                    print('adb transport/crash, restarting server', flush=True)
                    restart_server()
                time.sleep(0.4 * (attempt + 1))
        if check:
            raise last
        return b''

    def app(cmd, data=None):
        args2 = ["shell", "-T"]
        if data is None:
            args2.append("-n")
        args2.append("run-as " + PKG + " sh -c " + shlex.quote(cmd))
        return raw(args2, data=data)

    saved = []
    def recover_stale(rel):
        try:
            info = app(f"if test -e {rel}; then echo LIVE; else echo NOLIVE; fi; ls -1 {rel}.effab* 2>/dev/null || true").decode().splitlines()
            live = any(x.strip() == 'LIVE' for x in info)
            backups = [x.strip() for x in info if x.strip().startswith(rel + '.effab')]
            if not live and backups:
                pick = sorted(backups)[-1]
                app(f"mv -f {shlex.quote(pick)} {shlex.quote(rel)}")
                backups.remove(pick)
            for b in backups:
                if live:
                    app(f"rm -f {shlex.quote(b)}")
        except Exception as e:
            print('stale config recovery warning:', e, flush=True)
    def backup_once(rel):
        if any(r == rel for r, _ in saved):
            return
        recover_stale(rel)
        st = app(f"test -e {rel} && echo exists || echo absent").decode().strip()
        if st == "exists":
            app(f"mv {rel} {rel}.effab")
        saved.append((rel, st))
    def config(rel, data):
        backup_once(rel)
        app(f"umask 077; cat > {rel}", data)
        got = app("cat " + rel)
        if got.replace(b"\r\n", b"\n") != data.replace(b"\r\n", b"\n"):
            raise RuntimeError("config readback mismatch for " + rel)

    def stop():
        raw(["shell", "am", "force-stop", PKG], check=False)

    results = []
    bridge = api = None
    try:
        base_env = [e for e in co.build_env("c0") if e.split("=", 1)[0] not in DROP]
        # ensure deterministic baseline common flags (same as campaign environment)
        extra_env = {"LLAMA_MOE_VERIFY_CRC": "1", "LLAMA_MOE_VERIFY_CRC_ONCE": "0"}
        variants = args.variants.split(",")
        order = []
        for r in range(args.reps):
            seq = variants if r % 2 == 0 else list(reversed(variants))
            order += [(r, v) for v in seq]
        stop()
        backup_once(ENV)
        backup_once(RUNTIME)
        # reserve forwards once
        bridge = raw(["forward", "tcp:0", "tcp:8790"]).decode().strip()
        api = raw(["forward", "tcp:0", "tcp:8080"]).decode().strip()
        b = "http://127.0.0.1:" + bridge
        srv = "http://127.0.0.1:" + api
        for rep, vname in order:
            spec = VARIANTS[vname]
            stop()
            for _ in range(40):
                if not raw(["shell", "pidof", PKG + ":qwen"], check=False).strip():
                    break
                time.sleep(0.25)
            time.sleep(0.5)
            app("rm -f " + ENV + " " + RUNTIME)
            envmap = {}
            for item in base_env + [f"{k}={v}" for k, v in extra_env.items()] + [f"{k}={v}" for k, v in spec["env"].items()]:
                k, v = item.split("=", 1); envmap[k] = v
            env_list = [f"{k}={v}" for k, v in envmap.items()]
            rt = dict(BASE_RUNTIME); rt.update(spec["runtime"])
            config(ENV, ("\n".join(env_list) + "\n").encode())
            config(RUNTIME, json.dumps(rt, separators=(",", ":")).encode())
            raw(["shell", "am", "start", "-n", PKG + "/.MainActivity"])
            for _ in range(240):
                try:
                    req = urllib.request.Request(b + "/qwen/status", headers={"X-Hexora-Token": token})
                    if b"port 8080" in urllib.request.urlopen(req, timeout=3).read():
                        break
                except OSError:
                    pass
                time.sleep(0.5)
            else:
                raise TimeoutError("not ready " + vname)
            time.sleep(0.5)
            key = app("cat files/backend/qwen_api.key").decode().strip().splitlines()[-1].strip()
            headers = {"Content-Type": "application/json", "Authorization": "Bearer " + key}
            def complete(prompt, n):
                body = {"prompt": prompt, "n_predict": n, "temperature": 0,
                        "seed": 42, "stream": False, "return_tokens": True, "cache_prompt": False}
                last = None
                for _ in range(60):
                    req = urllib.request.Request(srv + "/completion", data=json.dumps(body).encode(), headers=headers)
                    try:
                        return json.loads(urllib.request.urlopen(req, timeout=300).read().decode("utf-8", "replace"))
                    except urllib.error.HTTPError as e:
                        last = e
                        if e.code not in (500, 503):
                            raise
                        time.sleep(1.0)
                raise last
            if not args.no_warmup:
                complete("warmup", 1)  # discard
            r = complete(co.PROMPTS[args.prompt_index], args.n_predict)
            t = r["timings"]
            row = dict(rep=rep, variant=vname, tokens=r["tokens"],
                       predicted_n=t.get("predicted_n"), predicted_ms=t.get("predicted_ms"),
                       tps=t.get("predicted_per_second"),
                       prompt_n=t.get("prompt_n"), prompt_ms=t.get("prompt_ms"),
                       prompt_tps=t.get("prompt_per_second"),
                       prompt_index=args.prompt_index, no_warmup=args.no_warmup,
                       runtime=rt, env={k: envmap[k] for k in spec["env"]})
            results.append(row)
            (args.out / f"rep{rep}-{vname}.json").write_text(json.dumps(r))
            (args.out / "results.jsonl").write_text("\n".join(json.dumps(x) for x in results) + "\n")
            print(json.dumps({k: row[k] for k in ("rep", "variant", "predicted_n", "predicted_ms", "tps", "prompt_n", "prompt_ms")}), flush=True)
    finally:
        try:
            stop()
            try:
                app("rm -f " + ENV + " " + RUNTIME)
            except Exception:
                pass
            for rel, st in saved:
                try:
                    if st == "exists":
                        app(f"mv {rel}.effab {rel}")
                    else:
                        app(f"rm -f {rel}.effab")
                except Exception:
                    pass
        finally:
            for p in (bridge, api):
                if p:
                    raw(["forward", "--remove", "tcp:" + p], check=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
