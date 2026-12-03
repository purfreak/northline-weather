"""Parsers for GHCN-Daily, Storm Events and HURDAT2. Read files, return plain records.

Storm Events free-text fields (EPISODE_NARRATIVE, EVENT_NARRATIVE) are deliberately never read:
untrusted text can carry prompt injection, and the counts are all we need (D15).
"""
from __future__ import annotations

import csv
import datetime as dt
import gzip
from dataclasses import dataclass
from pathlib import Path

from core.geo import Fix

ELEMENTS = {"SNOW": "snow", "TMAX": "tmax", "PRCP": "prcp"}


def parse_ghcn(path: Path, fmt: str, first: dt.date, last: dt.date) -> tuple[dict[dt.date, dict[str, int]], dt.date | None]:
    """Quality-passed SNOW/TMAX values by date (a value with any Q flag is dropped = missing),
    and the station's last date with any valid observation (its data-as-of)."""
    out: dict[dt.date, dict[str, int]] = {}
    last_obs: dt.date | None = None
    with open(path, newline="") as fh:
        if fmt == "ncei":
            for r in csv.DictReader(fh):
                d = dt.date.fromisoformat(r["DATE"])
                if d > last:
                    continue
                for col, el in ELEMENTS.items():
                    v = (r.get(col) or "").strip()
                    if not v:
                        continue
                    if (r.get(col + "_ATTRIBUTES") or ",,").split(",")[1]:
                        continue  # failed quality check
                    if d >= first:
                        out.setdefault(d, {})[el] = int(v)
                    last_obs = d if last_obs is None or d > last_obs else last_obs
        else:  # aws long format: ID,DATE,ELEMENT,DATA_VALUE,M_FLAG,Q_FLAG,S_FLAG,OBS_TIME
            for r in csv.DictReader(fh):
                el = ELEMENTS.get(r["ELEMENT"])
                if not el or r["Q_FLAG"]:
                    continue
                s = r["DATE"]
                d = dt.date(int(s[:4]), int(s[4:6]), int(s[6:8]))
                if d > last:
                    continue
                if d >= first:
                    out.setdefault(d, {})[el] = int(r["DATA_VALUE"])
                last_obs = d if last_obs is None or d > last_obs else last_obs
    return out, last_obs


def parse_damage(s: str) -> float | None:
    """'10.00K' -> 10000.0, '1.5M' -> 1500000.0, '0' -> 0.0, '' -> None (unknown, never zero)."""
    s = (s or "").strip().upper()
    if not s:
        return None
    mult = {"K": 1e3, "M": 1e6, "B": 1e9, "H": 1e2}
    try:
        if s[-1] in mult:
            return float(s[:-1]) * mult[s[-1]] if s[:-1] else None  # a bare "K" is unknown
        return float(s)
    except ValueError:
        return None


@dataclass(frozen=True)
class StormEventRow:
    event_id: int
    episode_id: int
    date: dt.date
    end_date: dt.date
    event_type: str
    state_fips: str
    cz_type: str
    cz_fips: int
    cz_name: str
    damage_property: float | None
    damage_raw: str


def parse_storm_events(path: Path, last: dt.date):
    """Yield rows (no narratives). Dates are the report's local begin/end dates."""
    with gzip.open(path, "rt", encoding="latin-1", newline="") as fh:
        for r in csv.DictReader(fh):
            ym = r["BEGIN_YEARMONTH"]
            d = dt.date(int(ym[:4]), int(ym[4:]), int(r["BEGIN_DAY"]))
            if d > last:
                continue
            eym = r["END_YEARMONTH"]
            yield StormEventRow(
                event_id=int(r["EVENT_ID"]), episode_id=int(r["EPISODE_ID"] or 0), date=d,
                end_date=dt.date(int(eym[:4]), int(eym[4:]), int(r["END_DAY"])),
                event_type=r["EVENT_TYPE"].strip(), state_fips=r["STATE_FIPS"].strip().zfill(2),
                cz_type=r["CZ_TYPE"].strip(), cz_fips=int(r["CZ_FIPS"]), cz_name=r["CZ_NAME"].strip(),
                damage_property=parse_damage(r["DAMAGE_PROPERTY"]), damage_raw=r["DAMAGE_PROPERTY"].strip(),
            )


@dataclass(frozen=True)
class Storm:
    id: str
    name: str
    fixes: list[Fix]


def parse_hurdat(path: Path) -> list[Storm]:
    storms: list[Storm] = []
    cur: Storm | None = None
    for line in path.read_text().splitlines():
        p = [x.strip() for x in line.split(",")]
        if not p or not p[0]:
            continue
        if p[0][:2].isalpha():  # header: AL092008, IKE, 38,
            cur = Storm(p[0], p[1], [])
            storms.append(cur)
            continue
        lat = float(p[4][:-1]) * (1 if p[4][-1] == "N" else -1)
        lon = float(p[5][:-1]) * (-1 if p[5][-1] == "W" else 1)
        t = dt.datetime.strptime(p[0] + p[1], "%Y%m%d%H%M")
        assert cur is not None
        cur.fixes.append(Fix(t, p[3], lat, lon, int(p[6])))
    return storms
