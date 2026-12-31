"""Compile and cross-check the native HX57 scheduler against the Python oracle.

Uses a local host C++ compiler (g++/clang++, CXX override), not WSL.
"""
import os, re, shutil, subprocess, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[2]
TMP = PROJECT / ".tmp" / "hx57_native"
TMP.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(HERE))
import gen_vectors  # noqa


def find_compiler():
    for cand in (os.environ.get("CXX"), "g++", "clang++"):
        if cand and shutil.which(cand):
            return shutil.which(cand)
    return None


def build(cxx, incdir, src, exe, extra=()):
    cmd = [cxx, "-O2", "-std=c++17", "-Wall", "-Wextra", "-Werror",
           *extra, "-I", str(incdir), str(src), "-o", str(exe)]
    cp = subprocess.run(cmd, capture_output=True, text=True)
    if cp.returncode != 0:
        print("compile failed:", " ".join(cmd))
        print(cp.stdout, cp.stderr)
        return None
    run = subprocess.run([str(exe)], capture_output=True, text=True, cwd=str(TMP))
    if run.returncode != 0:
        print(run.stdout, run.stderr)
        return None
    return run.stdout


def main():
    inc = TMP / "vectors.inc"
    cases, skipped = gen_vectors.gen(57, 64)
    inc.write_text(gen_vectors.cpp_str(cases), encoding="utf-8")
    n = len(cases)
    print(f"wrote {inc} cases={n} skipped={skipped}")
    # Permanent collision counterexample (GPU queue 0.01 vs 0.99 ms).
    assert cases[0]["key"] != cases[1]["key"], "fractional queue collision"
    assert cases[0]["devices"].count(1) == 4, cases[0]["devices"]
    assert cases[1]["devices"] == [0] * 8, cases[1]["devices"]
    # Hysteresis reproduces Python: dwell 0 keeps all-HTP, dwell 2 switches, force switches.
    assert cases[2]["devices"] == [0] * 8, cases[2]["devices"]
    assert cases[3]["devices"].count(1) == 4, cases[3]["devices"]
    assert cases[4]["devices"].count(1) == 4, cases[4]["devices"]
    cxx = find_compiler()
    if not cxx:
        print("no local C++ compiler found (set CXX)")
        return 1
    src = HERE / "native_main.cpp"
    o1 = build(cxx, TMP, src, TMP / ("native_test_policy.exe" if os.name == "nt" else "native_test_policy"))
    if not o1:
        return 1
    print("policy", o1.strip())
    m = re.search(r"hits=(\d+) misses=(\d+) fail=(\d+)", o1)
    if not m or int(m.group(1)) != n or int(m.group(2)) != 0 or int(m.group(3)) != 0:
        return 1
    if "bench_ops=" not in o1:
        print("missing fallback benchmark metrics")
        return 1
    o2 = build(cxx, TMP, src, TMP / ("native_test_fallback.exe" if os.name == "nt" else "native_test_fallback"), ("-DNO_POLICY",))
    if not o2:
        return 1
    print("fallback", o2.strip())
    m2 = re.search(r"hits=(\d+) misses=(\d+) fail=(\d+)", o2)
    if not m2 or int(m2.group(1)) != 0 or int(m2.group(2)) != n or int(m2.group(3)) != 0:
        return 1
    if "bench_ops=" not in o2:
        print("missing fallback benchmark metrics")
        return 1
    print("native tests OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
