"""'Tell me when something changes' (D12): diff a freshly built snapshot against the one it replaces.

Recorded in the new snapshot's `changes` table (history from earlier refreshes is carried forward) and served
at GET /api/changes. Uses the same deterministic core as the answers, so a reported rank move is exactly what
a user would now see.
"""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
from pathlib import Path

from core import analysis as A
from core.config import HAZARDS, get_config
from core.query import canonicalize
from core.store import Store

NEW_EVENT_METRICS = {"flood": ("flood day", "flood days"), "winter": ("winter day", "winter days"),
                     "heat": ("heat day", "heat days"), "hurricane": ("tropical-storm pass", "tropical-storm passes")}


def _rankings(store: Store, cfg) -> dict[str, dict]:
    """Default views users see: overall (years) and each hazard (winter by season, others by year)."""
    out = {}
    views = {"overall": {}} | {hz: {"hazards": [hz], "period": {"kind": "winter" if hz == "winter" else "year"}} for hz in HAZARDS}
    for name, raw in views.items():
        r = A.rank(store, cfg, canonicalize(raw, cfg, store.window))
        out[name] = {"period": r["period"]["label"],
                     "rows": {x["hub"]: {"rank": x["rank"], "score": x["score"],
                                         "means": {h: v["mean_per_period"] for h, v in x["hazards"].items()},
                                         "n_missing": {h: v["n_total"] - v["n_valid"] for h, v in x["hazards"].items()}}
                              for x in r["rows"]},
                     "not_ranked": [x["hub"] for x in r["not_ranked"]]}
    return out


def compute_changes(old: Store, new: Store) -> list[dict]:
    cfg = get_config()
    names = {h.id: h.name for h in cfg.hubs}
    labels = {h: cfg.hazard(h)["label"] for h in HAZARDS} | {"overall": "overall"}
    thr = float(cfg.methodology["changes"]["metric_change_threshold"])
    ch: list[dict] = []

    def add(kind, detail, hub=None, metric=None, payload=None):
        ch.append({"kind": kind, "hub_id": hub, "metric": metric, "detail": detail, "payload": payload})

    prev = old.meta
    add("refresh", f"Compared with snapshot {prev['snapshot_id']} (data as of {prev['data_as_of']['stations']})"
                   + (f": {prev['note']}" if prev.get("note") else "") + ".",
        payload={"previous_data_as_of": prev["data_as_of"], "previous_note": prev.get("note"),
                 "new_data_as_of": new.meta["data_as_of"]})
    if old.window != new.window:
        add("window", f"Default window moved from {old.window['years'][0]}–{old.window['years'][1]} to "
                      f"{new.window['years'][0]}–{new.window['years'][1]} (winters to "
                      f"{new.window['winters'][1]}–{(new.window['winters'][1] + 1) % 100:02d}).",
            payload={"old": old.window, "new": new.window})
    if old.meta.get("methodology_version") != new.meta.get("methodology_version"):
        add("methodology", f"Methodology changed from {old.meta.get('methodology_version')} to {new.meta.get('methodology_version')}.")

    old_zero, new_zero = old.meta.get("zero_snow_evidence") or {}, new.meta.get("zero_snow_evidence") or {}
    for hub in sorted(set(old_zero) ^ set(new_zero)):
        if hub in new_zero:
            add("coverage", f"{names[hub]}: winters without snowfall data are now treated as zero, because "
                            f"{new_zero[hub]['note'][0].lower()}{new_zero[hub]['note'][1:].split(';')[0]} "
                            f"(evidence rule, methodology {new.meta.get('methodology_version')}).", hub, "winter", new_zero[hub])
        else:
            add("coverage", f"{names[hub]}: no longer meets the zero-snow evidence rule; winters without snowfall data "
                            "are insufficient again.", hub, "winter")
    # reporting-change flags (D27): new flags and cleared flags are both news
    key = lambda f: (f["hub"], f["hazard"])
    old_f = {key(f): f for f in old.meta.get("reporting_change_flags") or []}
    new_f = {key(f): f for f in new.meta.get("reporting_change_flags") or []}
    for k in sorted(set(new_f) - set(old_f)):
        add("reporting_change", "New reporting-change flag. " + new_f[k]["detail"], k[0], k[1], new_f[k])
    for k in sorted(set(old_f) - set(new_f)):
        add("reporting_change", f"{names[k[0]]}: the reporting-change flag on {labels[k[1]].lower()} no longer applies.",
            k[0], k[1])
    ro, rn = _rankings(old, cfg), _rankings(new, cfg)
    for view in rn:
        o, n = ro[view]["rows"], rn[view]["rows"]
        for hub in n:
            if hub in o and o[hub]["rank"] != n[hub]["rank"]:
                direction = "up" if n[hub]["rank"] < o[hub]["rank"] else "down"
                add("rank_move", f"{names[hub]} moved {direction} from #{o[hub]['rank']} to #{n[hub]['rank']} in the "
                                 f"{labels[view].lower()} ranking ({rn[view]['period']}).", hub, view,
                    {"from": o[hub]["rank"], "to": n[hub]["rank"], "score_from": o[hub]["score"], "score_to": n[hub]["score"]})
        for hub in set(ro[view]["not_ranked"]) ^ set(rn[view]["not_ranked"]):
            now = "no longer ranked (insufficient data)" if hub in rn[view]["not_ranked"] else "now ranked (enough data)"
            add("coverage", f"{names[hub]} is {now} in the {labels[view].lower()} ranking.", hub, view)
        if view == "overall":
            continue
        hz = view
        for hub in n:
            if hub not in o:
                continue
            a, b = o[hub]["means"][hz], n[hub]["means"][hz]
            if a is not None and b is not None and (a == 0 and b > 0 or a and abs(b - a) / a >= thr):
                add("metric_change", f"{names[hub]}: {labels[hz].lower()} average changed from {a} to {b} "
                                     f"{cfg.hazard(hz)['unit']} per {'winter' if hz == 'winter' else 'year'} ({rn[view]['period']}).",
                    hub, hz, {"from": a, "to": b})
            # only news if the number of MISSING periods changed (not just because the window grew)
            if o[hub]["n_missing"][hz] != n[hub]["n_missing"][hz]:
                add("coverage", f"{names[hub]}: {labels[hz].lower()} is missing data for {n[hub]['n_missing'][hz]} periods "
                                f"(was {o[hub]['n_missing'][hz]}).", hub, hz)

    # new hazard days/events dated after the previous snapshot covered that source
    since = {"heat": old.meta["data_as_of"]["stations"], "winter": old.meta["data_as_of"]["stations"],
             "flood": old.meta["data_as_of"]["storm_events"], "hurricane": old.meta["data_as_of"]["hurricanes"]}
    for hub in names:
        for hz, label in NEW_EVENT_METRICS.items():
            cutoff = since[hz]
            first_year = int(cutoff[:4])
            dates: set[str] = set()
            for y in range(first_year, dt.date.today().year + 1):
                for e in new.evidence(hub, hz, f"year:{y}"):
                    if e["date"] > cutoff:
                        dates.add(e["date"])
            if dates:
                ds = sorted(dates)
                span = ds[0] if len(ds) == 1 else f"{ds[0]} to {ds[-1]}"
                add("new_events", f"{names[hub]}: {len(ds)} new {label[len(ds) != 1]} since {cutoff} ({span}).",
                    hub, hz, {"count": len(ds), "first": ds[0], "last": ds[-1], "since": cutoff})
    return ch


def finalize(tmp: Path, out: Path, manifest: dict, *, diff: bool = True) -> dict:
    summary = {k: manifest[k] for k in ("snapshot_id", "data_as_of", "default_window", "zone_gap_warnings")}
    if diff and out.exists():
        old, new = Store(out), Store(tmp)
        history = old.changes()            # always carried forward, even if nothing changed
        changes = compute_changes(old, new) if old.snapshot_id != new.snapshot_id else []
        db = sqlite3.connect(tmp)
        db.executemany("INSERT INTO changes VALUES (?,?,?,?,?,?,?)", [
            (h["snapshot_id"], h["previous_snapshot_id"], h["kind"], h["hub_id"], h["metric"], h["detail"],
             json.dumps(h["payload"]) if h["payload"] is not None else None) for h in history] + [
            (new.snapshot_id, old.snapshot_id, c["kind"], c["hub_id"], c["metric"], c["detail"],
             json.dumps(c["payload"]) if c["payload"] is not None else None) for c in changes])
        db.commit()
        db.close()
        summary["changes"] = len(changes) if old.snapshot_id != new.snapshot_id else "same snapshot id: history kept, nothing new"
    tmp.replace(out)
    (out.parent / "snapshot.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return summary
