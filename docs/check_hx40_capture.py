#!/usr/bin/env python3
"""Verifie une capture HX40 TOP (07 section 6) pour une epoch donnee.

Usage: python check_hx40_capture.py capture.log 1
Codes retour: 0 couverture interne complete et bornes respectees,
              1 capture incomplete/incoherente,
              2 identifiant invalide observe.
"""
import re
import sys


def inspect(path, epoch):
    seen, counts, bad, issues = set(), {}, [], []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if "HX40 " not in line:
                continue
            d = dict(re.findall(r"(\w+)=(\S+)", line))
            if d.get("epoch") != epoch:
                continue
            if "HX40 SHAPE" in line:
                issues.append("shape")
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
            seen.add((layer, row))
            bad.extend((layer, row, k, x) for k, x in enumerate(ids) if not 0 <= x < limit)
    missing = sorted(set(range(40)) - counts.keys())
    holes = sum(counts.values()) - len(seen)
    print("IDs", len(seen) * 8, "first_observed", min(bad, default=None),
          "missing", missing, "row_gaps", holes, "issues", issues)
    return 2 if bad else 1 if missing or holes or issues else 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print(__doc__)
        sys.exit(1)
    sys.exit(inspect(sys.argv[1], sys.argv[2]))
