"""Build the local snapshot: fetch -> parse -> compute -> write SQLite (atomically)."""
from __future__ import annotations

import calendar
import datetime as dt
import hashlib
import json
import logging
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path

from core.config import ROOT, Config, Hub
from core.geo import KM_PER_MILE, closest_approach  # noqa: F401  (KM_PER_MILE re-exported for scripts)
from core.hazards import HubEvent, SourceCoverage, TropicalPass, apply_zero_snow_evidence, compute_period_metrics
from core import reporting
from core.periods import Period, last_complete
from ingest import fetch
from ingest.parse import parse_ghcn, parse_hurdat, parse_storm_events

log = logging.getLogger("ingest")
BUILD_CODE = ("core/hazards.py", "core/reporting.py", "core/geo.py", "core/periods.py", "ingest/parse.py", "ingest/build.py")

SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE hubs (id TEXT PRIMARY KEY, name TEXT, state TEXT, lat REAL, lon REAL, county_fips TEXT,
                   county_name TEXT, zones TEXT, region TEXT);
CREATE TABLE stations (id TEXT, hub_id TEXT, rank INTEGER, name TEXT, last_obs TEXT, source_format TEXT,
                       PRIMARY KEY (hub_id, id));
CREATE TABLE storm_events (hub_id TEXT, event_id INTEGER, episode_id INTEGER, date TEXT, end_date TEXT,
                           event_type TEXT, area TEXT, area_label TEXT, damage_property REAL, damage_raw TEXT,
                           PRIMARY KEY (hub_id, event_id));
CREATE TABLE tropical_passes (hub_id TEXT, storm_id TEXT, name TEXT, date TEXT, distance_mi REAL, wind_kt REAL,
                              PRIMARY KEY (hub_id, storm_id));
CREATE TABLE period_metrics (hub_id TEXT, metric TEXT, period TEXT, kind TEXT, start_year INTEGER,
                             value INTEGER, sufficient INTEGER, coverage REAL, station_id TEXT, reason TEXT,
                             evidence TEXT, basis TEXT, PRIMARY KEY (hub_id, metric, period));
CREATE TABLE zone_report_counts (hub_id TEXT, year INTEGER, n INTEGER, PRIMARY KEY (hub_id, year));
CREATE TABLE changes (snapshot_id TEXT, previous_snapshot_id TEXT, kind TEXT, hub_id TEXT, metric TEXT,
                      detail TEXT, payload TEXT);
"""


def _month_end(d: dt.date) -> dt.date:
    return dt.date(d.year, d.month, calendar.monthrange(d.year, d.month)[1])


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def _match_hubs(cfg: Config):
    zone_idx: dict[tuple[str, int], list[Hub]] = defaultdict(list)
    county_idx: dict[str, Hub] = {}
    for h in cfg.hubs:
        for z in h.zones:
            zone_idx[(h.state_fips, z.zone)].append(h)
        county_idx[h.county_fips] = h

    def match(row) -> list[tuple[Hub, str, str]]:
        if row.cz_type == "Z":
            return [(h, "zone", h.zone_label(row.cz_fips)) for h in zone_idx.get((row.state_fips, row.cz_fips), [])
                    if any(z.zone == row.cz_fips and z.active(row.date.year) for z in h.zones)]
        if row.cz_type == "C":
            h = county_idx.get(row.state_fips + f"{row.cz_fips:03d}")
            return [(h, "county", f"county {h.county_fips} ({h.county_name})")] if h else []
        return []
    return match


def build(cfg: Config, *, raw: Path, out: Path, as_of: dt.date, offline: bool, note: str | None = None) -> dict:
    meth = cfg.methodology
    first_year = int(meth["window"]["first_year"])
    first_day = dt.date(first_year, 1, 1)
    inputs: dict[str, str] = {}

    # --- GHCN ------------------------------------------------------------------------------------
    obs: dict[str, dict] = {}
    last_obs: dict[str, dt.date] = {}
    fmt_of: dict[str, str] = {}
    for hub in cfg.hubs:
        for st in hub.stations:
            if st.id in obs:
                continue
            path, fmt = fetch.fetch_ghcn(st.id, raw, offline)
            inputs[path.name] = _sha(path)
            obs[st.id], lo = parse_ghcn(path, fmt, first_day, as_of)
            fmt_of[st.id] = fmt
            if lo:
                last_obs[st.id] = lo
            log.info("GHCN %s (%s): last obs %s", st.id, fmt, lo)
    primary_last = min(last_obs[h.stations[0].id] for h in cfg.hubs)
    stale = [(h.stations[0].id, last_obs[h.stations[0].id]) for h in cfg.hubs
             if (as_of - last_obs[h.stations[0].id]).days > 45]
    if stale:
        log.warning("STALE station data (>45 days before as-of): %s", stale)

    # --- Storm Events ----------------------------------------------------------------------------
    match = _match_hubs(cfg)
    keep_types = set()
    for h in ("winter",):
        keep_types |= set(meth["hazards"][h]["storm_event_types"])
    keep_types |= set(meth["hazards"]["flood"]["county_event_types"]) | set(meth["hazards"]["flood"]["zone_event_types"])
    for types in meth["damage"]["hazard_event_types"].values():
        keep_types |= set(types)
    events: dict[str, dict[int, tuple]] = defaultdict(dict)
    zone_counts: Counter = Counter()
    se_max = dt.date(first_year, 1, 1)
    for year, path in fetch.list_storm_event_files(raw, offline, first_year).items():
        if year > as_of.year:
            continue
        inputs[path.name] = _sha(path)
        for row in parse_storm_events(path, as_of):
            se_max = max(se_max, row.date)
            for hub, area, label in match(row):
                if area == "zone":
                    zone_counts[(hub.id, row.date.year)] += 1
                if row.event_type in keep_types:
                    events[hub.id][row.event_id] = (row, area, label)
    se_through = min(as_of, _month_end(se_max))

    # --- HURDAT2 ---------------------------------------------------------------------------------
    hz = meth["hazards"]["hurricane"]
    tropical, radius, min_wind = set(hz["tropical_status"]), float(hz["radius_miles"]), float(hz["min_wind_kt"])
    passes: dict[str, list[TropicalPass]] = defaultdict(list)
    last_season = 0
    for basin, path in fetch.fetch_hurdat(raw, offline).items():
        inputs[path.name] = _sha(path)
        for storm in parse_hurdat(path):
            fixes = [f for f in storm.fixes if f.time.date() <= as_of]
            if not fixes or fixes[0].time.year < first_year:
                continue
            last_season = max(last_season, fixes[0].time.year)
            for hub in cfg.hubs:
                a = closest_approach(hub.lat, hub.lon, fixes, tropical=tropical, min_wind_kt=min_wind)
                if a and a.distance_mi <= radius:
                    passes[hub.id].append(TropicalPass(storm.id, storm.name, a.time.date(), a.distance_mi, a.wind_kt))
    hurdat_through = min(as_of, dt.date(last_season, 12, 31))

    src = SourceCoverage(ghcn=last_obs, storm_events=se_through, hurdat=hurdat_through)

    # --- Metrics ---------------------------------------------------------------------------------
    periods = [Period("year", y) for y in range(first_year, as_of.year + 1)] + \
              [Period("winter", y) for y in range(first_year, as_of.year + 1) if Period("winter", y).first_day <= as_of]
    metrics = []
    zero_snow: dict[str, dict] = {}
    for hub in cfg.hubs:
        hub_events = [HubEvent(r.event_id, r.date, r.event_type, area, label) for r, area, label in events[hub.id].values()]
        hub_metrics = compute_period_metrics(cfg, hub, obs, hub_events, passes[hub.id], src, periods)
        ev = apply_zero_snow_evidence(cfg, hub, obs, hub_events, hub_metrics)
        if ev:
            zero_snow[hub.id] = ev
            log.info("zero-snow evidence rule applies to %s: %s", hub.id, ev)
        metrics += hub_metrics

    last_year = min(last_complete("year", primary_last), last_complete("year", se_through), last_complete("year", hurdat_through))
    last_winter = min(last_complete("winter", primary_last), last_complete("winter", se_through))
    flags = reporting.detect(cfg, metrics, first_year, last_year)
    for f in flags:
        log.warning("REPORTING CHANGE flagged: %s %s x%s reports, heavy-rain change %s%%", f["hub"], f["hazard"],
                    f["ratio"], f["control_change_pct"])
    # the id changes if the config, any input file, the cutoff OR the code that computes the numbers changes,
    # so a committee link can always tell whether it is looking at the same figures
    code = hashlib.sha256(b"".join((ROOT / f).read_bytes() for f in BUILD_CODE)).hexdigest()[:16]
    fp = hashlib.sha256((cfg.fingerprint + json.dumps(inputs, sort_keys=True) + as_of.isoformat() + code).encode()).hexdigest()[:8]
    snapshot_id = f"{primary_last:%Y%m%d}-{fp}"
    manifest = {
        "snapshot_id": snapshot_id,
        "built_at": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(),
        "as_of_cutoff": as_of.isoformat(),
        "methodology_version": cfg.version,
        "data_as_of": {"stations": primary_last.isoformat(), "storm_events": se_through.isoformat(),
                       "hurricanes": hurdat_through.isoformat()},
        "default_window": {"years": [first_year, last_year], "winters": [first_year, last_winter]},
        "inputs": inputs,
        "code_fingerprint": code,
        "zero_snow_evidence": zero_snow,
        "reporting_change_flags": flags,
        "note": note,
    }

    # --- Write -----------------------------------------------------------------------------------
    tmp = out.with_suffix(".sqlite.tmp")
    tmp.unlink(missing_ok=True)
    db = sqlite3.connect(tmp)
    db.executescript(SCHEMA)
    db.executemany("INSERT INTO meta VALUES (?, ?)", [(k, json.dumps(v)) for k, v in manifest.items()])
    region_of = {hid: r for r, members in cfg.regions.items() for hid in members}
    for hub in cfg.hubs:
        db.execute("INSERT INTO hubs VALUES (?,?,?,?,?,?,?,?,?)", (
            hub.id, hub.name, hub.state, hub.lat, hub.lon, hub.county_fips, hub.county_name,
            json.dumps([{"zone": hub.zone_label(z.zone), "from": z.start, "to": z.end} for z in hub.zones]),
            region_of.get(hub.id)))
        for rank, st in enumerate(hub.stations):
            lo = last_obs.get(st.id)
            db.execute("INSERT INTO stations VALUES (?,?,?,?,?,?)",
                       (st.id, hub.id, rank, st.name, lo.isoformat() if lo else None, fmt_of[st.id]))
        for r, area, label in events[hub.id].values():
            db.execute("INSERT INTO storm_events VALUES (?,?,?,?,?,?,?,?,?,?)", (
                hub.id, r.event_id, r.episode_id, r.date.isoformat(), r.end_date.isoformat(), r.event_type,
                area, label, r.damage_property, r.damage_raw))
        for t in passes[hub.id]:
            db.execute("INSERT INTO tropical_passes VALUES (?,?,?,?,?,?)",
                       (hub.id, t.storm_id, t.name, t.date.isoformat(), t.distance_mi, t.wind_kt))
        for y in range(first_year, as_of.year + 1):
            db.execute("INSERT INTO zone_report_counts VALUES (?,?,?)", (hub.id, y, zone_counts[(hub.id, y)]))
    db.executemany("INSERT INTO period_metrics VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", [
        (m.hub_id, m.metric, m.period.key, m.period.kind, m.period.start_year, m.value, int(m.sufficient),
         m.coverage, m.station_id, m.reason, json.dumps(m.evidence, separators=(",", ":")), m.basis) for m in metrics])
    db.commit()
    db.execute("VACUUM")
    db.close()

    gaps = [(h.id, y) for h in cfg.hubs for y in range(first_year, last_year + 1) if zone_counts[(h.id, y)] == 0]
    manifest["zone_gap_warnings"] = gaps
    if gaps:
        log.warning("hub-years with zero zone reports of any type (check zone mapping): %s", gaps)
    return {"tmp": tmp, "manifest": manifest}
