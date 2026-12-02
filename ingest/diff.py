"""Finalize a built snapshot: (M6: diff against the previous one), then atomically replace it."""
from __future__ import annotations

import json
from pathlib import Path


def finalize(tmp: Path, out: Path, manifest: dict, *, diff: bool = True) -> dict:
    tmp.replace(out)
    (out.parent / "snapshot.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return {k: manifest[k] for k in ("snapshot_id", "data_as_of", "default_window", "zone_gap_warnings")}
