#!/usr/bin/env python3
"""Regulateur thermique Hexora (reprend l'historique htp-npu-runtime, corrige).

Historique recupere depuis E:\\hexora\\deps\\htp-npu-runtime :
  - device/thermal_governor.sh   (seuil 60 C / hysteresis 50 C, GPU<->NPU)
  - device/thermal_governor3.sh  (filtre des zones *trip*)
  - governor/op15.py             (constraintes rmax/gmin/temp_max, profil par couche)
  - governor/op15_hw.py          (lecture des zones thermiques)

Bugs corriges par rapport a l'historique :
  - `read_gpu_temp()` ne renvoie plus 0 quand aucune zone GPU n'existe (0 etait
    interprete comme "froid" et le regulateur ne commutait jamais). Renvoie None.
  - unites : les zones en millidegres (27100) et en degres (45) sont distinguees ;
    une valeur 0 ou hors [-40, 150] C est traitee comme capteur indisponible.
  - `_profile_layers_real()` : l'ancien code faisait `per_token_us = 1000.0 / tps`
    puis `total_us = per_token_us * 1e6 * frac`, soit un facteur 1000 en trop.
    Correction : `per_token_us = 1_000_000.0 / tps`, `total_us = round(per_token_us * frac)`.

Nouvelle politique (priorite au statut thermique Android) :
  0 NONE      performances normales
  1 LIGHT     surveillance renforcee
  2 MODERATE  limiter la montee en charge
  3 SEVERE    reduire parallelisme et charge
  4 CRITICAL  suspendre les benchmarks (pas de migration thermique GPU<->NPU)
  5 EMERGENCY arreter proprement l'inference
  6 SHUTDOWN  respecter l'arret systeme

Le seuil historique GPU 60 C / hysteresis 50 C est conserve comme candidat
secondaire (niveau max 2) et ne peut jamais reduire le niveau Android.
Le regulateur est strictement en lecture seule sur le systeme : il ne touche
jamais aux protections thermiques OEM et n'ecrit aucun sysfs.

Utilisation :
  python tools/thermal_governor.py --self-test
  python tools/thermal_governor.py --once --source adb --serial <numero_de_serie>
  python tools/thermal_governor.py --source adb --jsonl thermal.jsonl \
      --stop-command "adb shell am force-stop com.hexora.harness"
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

THERMAL_LEVELS = {
    0: "NONE",
    1: "LIGHT",
    2: "MODERATE",
    3: "SEVERE",
    4: "CRITICAL",
    5: "EMERGENCY",
    6: "SHUTDOWN",
}

GPU_HOT_C = 60.0
GPU_HYST_LO_C = 50.0
TEMP_LEVEL_MAX = 2  # le seuil 60/50 ne peut produire que MODERATE au plus
# Seules les valeurs Android 4/5/6 peuvent depasser CRITICAL ; la vitesse de
# montee ne peut conduire qu'a CRITICAL (suspension des benchmarks), jamais a
# l'arret de l'inference.
RAMP_BUMP_CAP = 4
GPU_TYPES = ("gpuss", "gpu")
HOT_ZONE_TYPES = ("gpuss", "gpu", "cpu", "cluster", "soc", "ddr", "tsens",
                  "qmx", "nsphvx", "nsphmx")
TRIP_MARKERS = ("trip",)
POLICY: Dict[int, Dict[str, Any]] = {
    0: {"name": "NONE", "sample_interval_s": 2.0, "bench_allowed": True,
        "inference_allowed": True, "allow_draft": True,
        "allow_backend_switch": True, "thread_fraction": 1.0,
        "actions": ["performances normales"]},
    1: {"name": "LIGHT", "sample_interval_s": 1.0, "bench_allowed": True,
        "inference_allowed": True, "allow_draft": True,
        "allow_backend_switch": True, "thread_fraction": 1.0,
        "actions": ["surveillance renforcee"]},
    2: {"name": "MODERATE", "sample_interval_s": 1.0, "bench_allowed": True,
        "inference_allowed": True, "allow_draft": True,
        "allow_backend_switch": True, "thread_fraction": 0.75,
        "actions": ["limiter la montee en charge"]},
    3: {"name": "SEVERE", "sample_interval_s": 1.0, "bench_allowed": True,
        "inference_allowed": True, "allow_draft": False,
        "allow_backend_switch": False, "thread_fraction": 0.5,
        "actions": ["reduire parallelisme et charge"]},
    4: {"name": "CRITICAL", "sample_interval_s": 0.5, "bench_allowed": False,
        "inference_allowed": True, "allow_draft": False,
        "allow_backend_switch": False, "thread_fraction": 0.5,
        "actions": ["suspendre les benchmarks",
                    "pas de migration thermique GPU<->NPU"]},
    5: {"name": "EMERGENCY", "sample_interval_s": 0.5, "bench_allowed": False,
        "inference_allowed": False, "allow_draft": False,
        "allow_backend_switch": False, "thread_fraction": 0.0,
        "actions": ["arreter proprement l'inference"]},
    6: {"name": "SHUTDOWN", "sample_interval_s": 1.0, "bench_allowed": False,
        "inference_allowed": False, "allow_draft": False,
        "allow_backend_switch": False, "thread_fraction": 0.0,
        "actions": ["respecter l'arret systeme", "arreter le regulateur"]},
}


def parse_temp_c(raw: Any) -> Optional[float]:
    """Convertit une valeur brute sysfs en degres C, ou None si invalide.

    Les zones de ce telephone sont en millidegres (27100 -> 27.1). Certaines
    zones ou ROMs exposent directement des degres (45 -> 45.0). Une valeur 0
    ou hors plage est un capteur indisponible et ne doit jamais etre lue comme
    "froid".
    """
    try:
        v = float(str(raw).strip())
    except (TypeError, ValueError):
        return None
    if v == 0:
        return None
    if abs(v) > 150:
        v = v / 1000.0
    if v < -40.0 or v > 150.0:
        return None
    return round(v, 1)


def is_trip_zone(zone_type: str) -> bool:
    t = (zone_type or "").lower()
    return any(m in t for m in TRIP_MARKERS)


def parse_zones_lines(lines: List[str]) -> List[Dict[str, Any]]:
    """Parse des lignes 'zone|type|raw' (sortie adb ou locale)."""
    zones: List[Dict[str, Any]] = []
    for line in lines:
        line = line.strip()
        if not line or "|" not in line:
            continue
        try:
            path, ztype, raw = line.split("|", 2)
        except ValueError:
            continue
        ztype = ztype.strip()
        if not ztype or is_trip_zone(ztype):
            continue
        temp_c = parse_temp_c(raw)
        if temp_c is None:
            continue
        zones.append({"zone": path.strip().rsplit("/", 1)[-1],
                      "type": ztype, "temp_c": temp_c})
    return zones


def read_gpu_temp_c(zones: List[Dict[str, Any]]) -> Optional[float]:
    """Temperature GPU max, ou None si aucune zone GPU reelle.

    Corrige l'historique : ne renvoie plus 0 quand aucune zone gpuss*/gpu*
    n'existe (0 signifiait "froid" et bloquait toute commutation).
    """
    temps = [z["temp_c"] for z in zones
             if str(z.get("type", "")).lower().startswith(GPU_TYPES)]
    if not temps:
        return None
    return round(max(temps), 1)


def read_max_zone_temp_c(zones: List[Dict[str, Any]]) -> Optional[float]:
    temps = [z["temp_c"] for z in zones
             if str(z.get("type", "")).lower().startswith(HOT_ZONE_TYPES)]
    if not temps:
        return None
    return round(max(temps), 1)


def parse_android_thermal_status(text: str) -> Optional[int]:
    m = re.search(r"Thermal Status:\s*(-?\d+)", text or "")
    if not m:
        return None
    try:
        v = int(m.group(1))
    except ValueError:
        return None
    if 0 <= v <= 6:
        return v
    return None


def profile_layers_real(measured_tps: Optional[float],
                        layers: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Repartition par couche, corrigee en unites.

    per_token_us = 1_000_000 / tps ; total_us = round(per_token_us * frac).
    staging/compute/sync restent des ESTIMATIONS (pas des mesures reelles).
    """
    if not measured_tps or measured_tps <= 0:
        return []
    per_token_us = 1_000_000.0 / measured_tps
    total_params = sum(int(l.get("params", 0)) for l in layers) or 1
    out: List[Dict[str, Any]] = []
    for l in layers:
        frac = int(l.get("params", 0)) / total_params
        total_us = round(per_token_us * frac)
        staging = int(total_us * 0.55)
        compute = int(total_us * 0.30)
        sync = max(1, total_us - staging - compute)
        out.append({"layer": l.get("id"), "params": int(l.get("params", 0)),
                    "frac": round(frac, 6), "total_us": total_us,
                    "staging_us": staging, "compute_us": compute,
                    "sync_us": sync, "estimated": True})
    return out


@dataclass
class GovernorState:
    prev_temp_level: int = 0
    last_level: Optional[int] = None
    last_ts: Optional[float] = None
    last_gpu_temp_c: Optional[float] = None
    rate_c_per_s: Optional[float] = None
    emergency_fired: bool = False
    migration_cost_ms: Optional[float] = None
    useful_tps: Optional[float] = None
    history: List[Tuple[float, float]] = field(default_factory=list)


def compute_level(android_status: Optional[int], gpu_temp_c: Optional[float],
                  state: GovernorState, now: float) -> Tuple[int, int, List[str]]:
    """Retourne (niveau final, niveau thermique secondaire, raisons).

    Priorite au statut Android. Un statut inconnu n'est jamais suppose NONE :
    on maintient au moins LIGHT (surveillance renforcee).
    """
    reasons: List[str] = []
    if android_status is None:
        base = 1
        reasons.append("android_status_inconnu->LIGHT")
    else:
        base = max(0, min(6, int(android_status)))
        reasons.append(f"android_status={base}")

    # Seuil GPU historique 60/50 C avec hysteresis, plafonne a MODERATE.
    if gpu_temp_c is not None:
        if gpu_temp_c >= GPU_HOT_C:
            state.prev_temp_level = TEMP_LEVEL_MAX
            reasons.append(f"gpu_temp={gpu_temp_c}C>={GPU_HOT_C}->temp_level={TEMP_LEVEL_MAX}")
        elif gpu_temp_c <= GPU_HYST_LO_C:
            state.prev_temp_level = 0
            reasons.append(f"gpu_temp={gpu_temp_c}C<={GPU_HYST_LO_C}->temp_level=0")
        else:
            reasons.append(f"gpu_temp={gpu_temp_c}C zone d'hysteresis->temp_level={state.prev_temp_level}")
    else:
        reasons.append("gpu_temp_indisponible(temp_level_maintenu)")
    temp_level = max(0, min(TEMP_LEVEL_MAX, state.prev_temp_level))

    level = max(base, temp_level)

    # Vitesse de montee (C/s) sur les echantillons recents.
    rate = None
    if gpu_temp_c is not None:
        state.history.append((now, gpu_temp_c))
        state.history = [(t, v) for t, v in state.history if now - t <= 10.0]
        if len(state.history) >= 2:
            t0, v0 = state.history[0]
            dt = now - t0
            if dt > 0:
                rate = (gpu_temp_c - v0) / dt
    state.rate_c_per_s = round(rate, 2) if rate is not None else None
    if rate is not None and rate >= 2.0:
        bumped = min(RAMP_BUMP_CAP, level + 1)
        if bumped > level:
            reasons.append(f"ramp={rate:.2f}C/s->bump {level}->{bumped}")
        level = bumped
    elif rate is not None:
        reasons.append(f"ramp={rate:.2f}C/s")

    return level, temp_level, reasons


def policy_for(level: int) -> Dict[str, Any]:
    return dict(POLICY[max(0, min(6, int(level)))])


def sample_adb(serial: Optional[str]) -> Tuple[List[Dict[str, Any]], Optional[int], Dict[str, Any]]:
    cmd = ["adb"]
    if serial:
        cmd += ["-s", serial]
    cmd += ["shell",
            'for z in /sys/class/thermal/thermal_zone*; do echo "$z|$(cat $z/type 2>/dev/null)|$(cat $z/temp 2>/dev/null)"; done; '
            'echo "@@KGSL|$(cat /sys/class/kgsl/kgsl-3d0/temp 2>/dev/null)"; '
            'echo "@@TS"; dumpsys thermalservice | head -30; '
            'echo "@@MEM"; cat /proc/meminfo | head -3; '
            'echo "@@FREQ"; for c in /sys/devices/system/cpu/cpu[0-9]*/cpufreq/scaling_cur_freq; do cat $c 2>/dev/null; done']
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=25).stdout
    zone_lines, ts_lines, mem_lines, freq_lines = [], [], [], []
    section = "zones"
    kgsl_raw = None
    for line in out.splitlines():
        if line.startswith("@@KGSL|"):
            kgsl_raw = line.split("|", 1)[1].strip()
            continue
        if line.startswith("@@TS"):
            section = "ts"
            continue
        if line.startswith("@@MEM"):
            section = "mem"
            continue
        if line.startswith("@@FREQ"):
            section = "freq"
            continue
        if section == "zones":
            zone_lines.append(line)
        elif section == "ts":
            ts_lines.append(line)
        elif section == "mem":
            mem_lines.append(line)
        elif section == "freq":
            freq_lines.append(line)
    zones = parse_zones_lines(zone_lines)
    kgsl = parse_temp_c(kgsl_raw) if kgsl_raw else None
    if kgsl is not None:
        zones.append({"zone": "kgsl-3d0", "type": "gpu-kgsl", "temp_c": kgsl})
    android_status = parse_android_thermal_status("\n".join(ts_lines))
    extra: Dict[str, Any] = {"mem_available_mb": None, "cpu_freq_mhz_max": None}
    for l in mem_lines:
        m = re.match(r"MemAvailable:\s*(\d+)\s*kB", l)
        if m:
            extra["mem_available_mb"] = round(int(m.group(1)) / 1024.0, 1)
    freqs = []
    for l in freq_lines:
        try:
            v = float(l.strip())
            if v > 0:
                freqs.append(v / 1000.0)  # kHz -> MHz
        except ValueError:
            pass
    if freqs:
        extra["cpu_freq_mhz_max"] = round(max(freqs), 1)
    return zones, android_status, extra


def sample_local() -> Tuple[List[Dict[str, Any]], Optional[int], Dict[str, Any]]:
    lines: List[str] = []
    base = "/sys/class/thermal"
    if os.path.isdir(base):
        for name in sorted(os.listdir(base)):
            if not name.startswith("thermal_zone"):
                continue
            d = os.path.join(base, name)
            try:
                ztype = open(os.path.join(d, "type"), encoding="utf-8").read().strip()
                raw = open(os.path.join(d, "temp"), encoding="utf-8").read().strip()
                lines.append(f"{d}|{ztype}|{raw}")
            except Exception:
                continue
    zones = parse_zones_lines(lines)
    android_status = None
    try:
        out = subprocess.run(["dumpsys", "thermalservice"], capture_output=True,
                             text=True, timeout=10).stdout
        android_status = parse_android_thermal_status(out)
    except Exception:
        pass
    extra: Dict[str, Any] = {"mem_available_mb": None, "cpu_freq_mhz_max": None}
    try:
        for l in open("/proc/meminfo", encoding="utf-8"):
            m = re.match(r"MemAvailable:\s*(\d+)\s*kB", l)
            if m:
                extra["mem_available_mb"] = round(int(m.group(1)) / 1024.0, 1)
                break
    except Exception:
        pass
    return zones, android_status, extra


def make_sample(state: GovernorState, zones: List[Dict[str, Any]],
                android_status: Optional[int], extra: Dict[str, Any],
                now: float) -> Dict[str, Any]:
    gpu_temp = read_gpu_temp_c(zones)
    max_temp = read_max_zone_temp_c(zones)
    level, temp_level, reasons = compute_level(android_status, gpu_temp, state, now)
    pol = policy_for(level)
    state.last_level = level
    state.last_ts = now
    state.last_gpu_temp_c = gpu_temp
    return {
        "ts": round(now, 3),
        "level": level,
        "name": THERMAL_LEVELS[level],
        "android_status": android_status,
        "gpu_temp_c": gpu_temp,
        "gpu_temp_available": gpu_temp is not None,
        "max_zone_temp_c": max_temp,
        "temp_level": temp_level,
        "ramp_c_per_s": state.rate_c_per_s,
        "mem_available_mb": extra.get("mem_available_mb"),
        "cpu_freq_mhz_max": extra.get("cpu_freq_mhz_max"),
        "migration_cost_ms": state.migration_cost_ms,
        "useful_tps": state.useful_tps,
        "policy": pol,
        "reasons": reasons,
    }


def self_test() -> int:
    errs: List[str] = []

    def check(cond: bool, msg: str) -> None:
        if not cond:
            errs.append(msg)

    check(parse_temp_c("27100") == 27.1, "millidegres 27100 -> 27.1")
    check(parse_temp_c("45") == 45.0, "degres 45 -> 45.0")
    check(parse_temp_c("0") is None, "0 -> capteur indisponible")
    check(parse_temp_c("999999") is None, "valeur hors plage -> None")
    zones = parse_zones_lines([
        "thermal_zone0|gpuss-0|61000",
        "thermal_zone1|gpuss-trip|90000",
        "thermal_zone2|cpu-0|45000",
    ])
    check(len(zones) == 2, "zone trip ignoree")
    check(read_gpu_temp_c(zones) == 61.0, "gpu temp max")
    check(read_gpu_temp_c([{"type": "cpu-0", "temp_c": 45.0}]) is None,
          "aucune zone GPU -> None et non 0")
    check(read_max_zone_temp_c([{"type": "cpu-0", "temp_c": 45.0}]) == 45.0,
          "max zone")
    check(parse_android_thermal_status("Thermal Status: 4") == 4, "statut android")
    check(parse_android_thermal_status("rien") is None, "statut absent -> None")

    st = GovernorState()
    lvl, tl, _ = compute_level(0, 61.0, st, 100.0)
    check((lvl, tl) == (2, 2), "gpu 61 C -> MODERATE (niveau 2)")
    lvl, tl, _ = compute_level(0, 55.0, st, 101.0)
    check((lvl, tl) == (2, 2), "hysteresis 55 C maintient MODERATE")
    lvl, tl, _ = compute_level(0, 49.0, st, 102.0)
    check((lvl, tl) == (0, 0), "gpu 49 C -> NONE")
    st2 = GovernorState()
    lvl, _, _ = compute_level(4, 30.0, st2, 100.0)
    check(lvl == 4, "statut android prioritaire (4 > temp)")
    lvl, _, _ = compute_level(0, 61.0, GovernorState(), 100.0)
    check(lvl == 2, "android 0 + gpu 61 -> 2")
    lvl, _, _ = compute_level(None, 30.0, GovernorState(), 100.0)
    check(lvl == 1, "statut inconnu -> au moins LIGHT")
    # Rampe : +6 C en 1 s => bump plafonne a CRITICAL (4), jamais 5.
    st3 = GovernorState()
    st3.history = [(99.0, 40.0)]
    lvl, _, _ = compute_level(0, 46.0, st3, 100.0)
    check(lvl == 1, "rampe 6 C/s -> bump 0->1")
    st4 = GovernorState()
    st4.history = [(99.0, 40.0)]
    lvl, _, _ = compute_level(4, 46.0, st4, 100.0)
    check(lvl == 4, "rampe ne depasse pas CRITICAL (pas d'arret inference)")

    layers = [{"id": 0, "params": 75}, {"id": 1, "params": 25}]
    prof = profile_layers_real(10.0, layers)
    check(prof[0]["total_us"] == 75000, f"profil 10 tps 75% -> 75000 us, obtenu {prof[0]['total_us']}")
    check(prof[1]["total_us"] == 25000, "profil 10 tps 25% -> 25000 us")
    check(profile_layers_real(0, layers) == [], "tps 0 -> pas de profil")
    check(POLICY[4]["bench_allowed"] is False and POLICY[4]["inference_allowed"] is True,
          "CRITICAL suspend benchmarks, garde inference")
    check(POLICY[5]["inference_allowed"] is False, "EMERGENCY arrete inference")
    check(THERMAL_LEVELS[6] == "SHUTDOWN", "SHUTDOWN nom")
    check(policy_for(3)["allow_backend_switch"] is False,
          "SEVERE interdit migration de backends")

    if errs:
        print("SELF-TEST FAIL:")
        for e in errs:
            print(" -", e)
        return 1
    print("SELF-TEST OK (thermal governor)")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Regulateur thermique Hexora")
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--source", choices=["auto", "adb", "local"], default="auto")
    ap.add_argument("--serial", default=os.environ.get("ANDROID_SERIAL"))
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--max-samples", type=int, default=0)
    ap.add_argument("--interval", type=float, default=0.0,
                    help="force l'intervalle (sinon politique)")
    ap.add_argument("--jsonl", default="")
    ap.add_argument("--useful-tps", type=float, default=None)
    ap.add_argument("--migration-cost-ms", type=float, default=None)
    ap.add_argument("--stop-command", default="",
                    help="commande executee une fois a l'entree en EMERGENCY/SHUTDOWN")
    args = ap.parse_args(argv)
    if args.self_test:
        return self_test()

    source = args.source
    if source == "auto":
        source = "local" if os.path.isdir("/sys/class/thermal") else "adb"
    state = GovernorState(useful_tps=args.useful_tps,
                          migration_cost_ms=args.migration_cost_ms)
    out = open(args.jsonl, "a", encoding="utf-8") if args.jsonl else None
    samples = 0
    try:
        while True:
            now = time.time()
            if source == "adb":
                zones, status, extra = sample_adb(args.serial)
            else:
                zones, status, extra = sample_local()
            sample = make_sample(state, zones, status, extra, now)
            line = json.dumps(sample, ensure_ascii=False)
            print(line, flush=True)
            if out:
                out.write(line + "\n")
                out.flush()
            level = sample["level"]
            if level >= 5 and not state.emergency_fired:
                state.emergency_fired = True
                if args.stop_command:
                    try:
                        subprocess.run(shlex.split(args.stop_command, posix=(os.name != "nt")),
                                       timeout=10, check=False)
                    except Exception as exc:
                        print(f"stop-command error: {exc}", file=sys.stderr)
            if level < 5:
                state.emergency_fired = False
            if level >= 6:
                return 0
            samples += 1
            if args.once or (args.max_samples and samples >= args.max_samples):
                return 0
            interval = args.interval or sample["policy"]["sample_interval_s"]
            time.sleep(max(0.1, interval))
    finally:
        if out:
            out.close()


if __name__ == "__main__":
    sys.exit(main())
