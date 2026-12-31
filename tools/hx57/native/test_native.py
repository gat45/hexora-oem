"""Compile and cross-check the native HX57 scheduler against the Python oracle."""
import subprocess, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[2]
TMP = PROJECT / ".tmp" / "hx57_native"
TMP.mkdir(parents=True, exist_ok=True)


def wsl_path(p: Path) -> str:
    s = str(p.resolve())
    return "/mnt/" + s[0].lower() + "/" + s[3:].replace("\\", "/")


def main():
    inc = TMP / "vectors.inc"
    r = subprocess.run([sys.executable, "-B", "-u", "-X", "utf8", str(HERE / "gen_vectors.py"),
                        str(inc), "57", "64"], capture_output=True, text=True)
    print(r.stdout.strip())
    if r.returncode != 0:
        print(r.stderr); return 1
    exe = TMP / "native_test"
    src = HERE / "native_main.cpp"
    incdir = TMP
    def build_run(tag, extra=""):
        out_exe = TMP / ("native_test_" + tag)
        cmd = (f"g++ -O2 -std=c++17 -Wall -Wextra -Werror {extra} -I {wsl_path(incdir)} "
               f"{wsl_path(src)} -o {wsl_path(out_exe)} && {wsl_path(out_exe)}")
        rr = subprocess.run(["wsl.exe", "--", "bash", "-lc", cmd], capture_output=True, text=True)
        print(tag, rr.stdout.strip())
        if rr.returncode != 0:
            print(rr.stderr); return None
        return rr.stdout
    o1 = build_run("policy")
    if not o1 or "fail=0" not in o1 or "misses=0" not in o1 or "hits=64" not in o1:
        return 1
    o2 = build_run("fallback", "-DNO_POLICY")
    if not o2 or "fail=0" not in o2 or "hits=0" not in o2 or "misses=64" not in o2:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
