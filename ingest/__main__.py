"""Ingest CLI.

    python -m ingest build [--as-of YYYY-MM-DD] [--offline] [--out data/northline.sqlite]
    python -m ingest discover-zones TX CA ...     # audit forecast-zone mapping (see ingest/discover_zones.py)
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import sys
from pathlib import Path

from core.config import ROOT, load_config


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ingest")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="download (unless --offline), normalize, write the SQLite snapshot")
    b.add_argument("--as-of", type=dt.date.fromisoformat, default=dt.date.today(),
                   help="ignore all data after this date (used to build an earlier snapshot)")
    b.add_argument("--offline", action="store_true", help="use only files already in data/raw/")
    b.add_argument("--raw", type=Path, default=ROOT / "data" / "raw")
    b.add_argument("--out", type=Path, default=ROOT / "data" / "northline.sqlite")
    b.add_argument("--note", default=None, help="label stored with the snapshot (e.g. 'simulated earlier refresh')")
    b.add_argument("--no-diff", action="store_true", help="do not compute changes against the existing snapshot")
    z = sub.add_parser("discover-zones", help="list forecast zones per hub state across years")
    z.add_argument("states", nargs="*")
    z.add_argument("--raw", type=Path, default=ROOT / "data" / "raw")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    if args.cmd == "build":
        from ingest.build import build
        from ingest.diff import finalize
        cfg = load_config()
        res = build(cfg, raw=args.raw, out=args.out, as_of=args.as_of, offline=args.offline, note=args.note)
        summary = finalize(res["tmp"], args.out, res["manifest"], diff=not args.no_diff)
        print(json.dumps(summary, indent=2))
        return 0
    if args.cmd == "discover-zones":
        from ingest.discover_zones import discover
        discover(args.raw, args.states)
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
