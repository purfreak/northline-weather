"""Audit tool for the forecast-zone mapping in config/hubs.yaml.

Lists every Storm Events forecast zone (number + name) per state with the years it appears and its report
count, and marks the zones currently mapped to a hub. Zones are renumbered and renamed over time (Cook 2020,
Harris 2018, LA 2022, Seattle 2006/2014/2025), so review this after each yearly refresh.

    python -m ingest discover-zones TX CA
"""
from __future__ import annotations

import csv
import gzip
from collections import defaultdict
from pathlib import Path

from core.config import STATE_FIPS, load_config


def discover(raw: Path, states: list[str]) -> None:
    cfg = load_config()
    states = states or sorted({h.state for h in cfg.hubs})
    want = {STATE_FIPS[s]: s for s in states}
    mapped = {(h.state_fips, z.zone): h.name for h in cfg.hubs for z in h.zones}
    seen: dict[tuple, list] = defaultdict(lambda: [9999, 0, 0])
    for path in sorted((raw / "stormevents").glob("*.csv.gz")):
        with gzip.open(path, "rt", encoding="latin-1", newline="") as fh:
            for r in csv.DictReader(fh):
                sf = r["STATE_FIPS"].zfill(2)
                if r["CZ_TYPE"] != "Z" or sf not in want:
                    continue
                k = (sf, int(r["CZ_FIPS"]), r["CZ_NAME"].strip(), r["WFO"])
                y = int(r["YEAR"])
                s = seen[k]
                s[0], s[1], s[2] = min(s[0], y), max(s[1], y), s[2] + 1
    for (sf, zone, name, wfo), (a, b, n) in sorted(seen.items()):
        mark = f"  <- {mapped[(sf, zone)]}" if (sf, zone) in mapped else ""
        print(f"{want[sf]}-Z{zone:03d} {wfo} {name[:60]:60s} {a}-{b} n={n}{mark}")
