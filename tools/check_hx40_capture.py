#!/usr/bin/env python3
"""Verifie une capture HX40 TOP (07 section 6) pour une epoch (et un PID optionnel).

Usage: python check_hx40_capture.py capture.log 1 [pid]
Codes retour: 0 couverture interne complete et bornes respectees,
              1 capture incomplete/incoherente,
              2 identifiant invalide ou doublon observe.
Filtre par PID quand fourni pour eviter de melanger cold load / reload.
"""
import re
import sys


def inspect(path, epoch, pid_filter=None):
    seen, counts, bad, issues = set(), {}, [], []
    pids = set()
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if "HX40 " not in line:
                continue
            d = dict(re.findall(r"(\w+)=(\S+)", line))
            if d.get("epoch") != str(epoch):
                continue
            prefix=line.split("HX40 ",1)[0]
            m=re.search(r"\(\s*(\d+)\)",prefix) or re.search(
                r"^\s*(?:\d{4}-)?\d\d-\d\d\s+\d\d:\d\d:\d\d\.\d+\s+(\d+)\s+\d+\s+",prefix)
            pid=m.group(1) if m else d.get("pid","unknown")
            if pid_filter is not None and pid!=str(pid_filter):
                continue
            pids.add(pid)
            if "HX40 READ_A" in line:
                issues.append("read_a")
            if "HX40 SHAPE" in line:
                issues.append("shape")
            if "HX40 INVALID" in line:
                try:
                    bad.append((int(d.get("layer", -1)), int(d.get("row", -1)),
                                int(d.get("rank", -1)), int(d.get("id", 0))))
                except Exception:
                    bad.append(("invalid", line.strip()[:80]))
                continue
            if "HX40 TOP " not in line:
                continue
            try:
                layer, row, rows, limit = map(int, (d[k] for k in ("layer", "row", "rows", "limit")))
                ids = list(map(int, d["ids"].split(",")))
            except Exception:
                issues.append("parse")
                continue
            if not (0 <= layer < 40 and 0 <= row < rows and len(ids) == 8 and limit == 256):
                issues.append("layout")
                continue
            if (layer, row) in seen or counts.setdefault(layer, rows) != rows:
                issues.append("duplicate/layout")
            if len(set(ids)) != 8:
                issues.append("duplicate_ids")
            seen.add((layer, row))
            bad.extend((layer, row, k, x) for k, x in enumerate(ids) if not 0 <= x < limit)
    if len(pids)>1:issues.append("mixed_pids")
    if len(set(counts.values()))>1:issues.append("mixed_widths")
    missing = sorted(set(range(40)) - counts.keys())
    holes = sum(counts.values()) - len(seen)
    print("IDs", len(seen) * 8, "first_observed", bad[0] if bad else None,
          "missing", missing, "row_gaps", holes, "issues", issues,
          "pids", sorted(pids)[:8])
    return 2 if bad or "duplicate_ids" in issues else 1 if missing or holes or issues else 0


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4):
        print(__doc__)
        sys.exit(1)
    filter_pid = sys.argv[3] if len(sys.argv) == 4 else None
    sys.exit(inspect(sys.argv[1], sys.argv[2], filter_pid))
