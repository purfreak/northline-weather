"""Hazard metrics per hub and period, with coverage and evidence. Pure functions (no I/O).

Rules (see config/methodology.yaml):
- Missing is never zero. A station-based value exists for a period only if one station in the hub's ordered
  list has a valid observation on >= min_period_coverage of the period's days. Stations are never mixed
  within a period; the station used is recorded.
- Winter needs sufficient station snow data for the period. Reports alone never stand in (no
  "reports only" fallback).
- A period that extends past what a source covers is insufficient ("incomplete period").
- Every counted day carries its evidence (station value or Storm Events / HURDAT2 id).
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Iterable

from core.config import Config, Hub
from core.periods import Period

# Station observations: station_id -> date -> element -> value (only quality-passed values are present)
StationObs = dict[str, dict[dt.date, dict[str, int]]]


@dataclass(frozen=True)
class HubEvent:
    event_id: int
    date: dt.date
    event_type: str
    area: str          # "zone" or "county"
    area_label: str    # e.g. "CO-Z040" or "county 08031"


@dataclass(frozen=True)
class TropicalPass:
    storm_id: str
    name: str
    date: dt.date
    distance_mi: float
    wind_kt: float


@dataclass(frozen=True)
class SourceCoverage:
    """Last date each source covers (inclusive)."""
    ghcn: dict[str, dt.date]      # per station: last observation date
    storm_events: dt.date
    hurdat: dt.date


@dataclass
class PeriodMetric:
    hub_id: str
    metric: str
    period: Period
    value: int | None
    sufficient: bool
    coverage: float | None = None
    station_id: str | None = None
    reason: str | None = None          # why insufficient, human-readable
    evidence: list[dict] = field(default_factory=list)
    basis: str = "observed"            # or "zero_by_evidence" (D25)


def _choose_station(hub: Hub, obs: StationObs, element: str, period: Period, min_cov: float
                    ) -> tuple[str | None, float, dict[str, float]]:
    """First station in the hub's list meeting coverage. Returns (station or None, its coverage, all coverages)."""
    covs: dict[str, float] = {}
    for st in hub.stations:
        days = obs.get(st.id, {})
        n = sum(1 for d in period.days() if element in days.get(d, {}))
        covs[st.id] = n / period.n_days
        if covs[st.id] >= min_cov:
            return st.id, covs[st.id], covs
    return None, max(covs.values(), default=0.0), covs


def _low_coverage_reason(element_label: str, covs: dict[str, float]) -> str:
    parts = ", ".join(f"{sid} {c:.0%}" for sid, c in covs.items())
    return f"insufficient {element_label} data: no station reached the coverage threshold ({parts})"


def compute_period_metrics(cfg: Config, hub: Hub, obs: StationObs, events: Iterable[HubEvent],
                           passes: Iterable[TropicalPass], src: SourceCoverage,
                           periods: Iterable[Period]) -> list[PeriodMetric]:
    meth = cfg.methodology
    min_cov = float(meth["coverage"]["min_period_coverage"])
    snow_min = int(meth["hazards"]["winter"]["snow_min_mm"])
    tmax_min = int(meth["hazards"]["heat"]["tmax_min_c10"])
    rain_min = int(meth["metrics"]["heavy_rain_days"]["prcp_min_mm10"])
    winter_types = set(meth["hazards"]["winter"]["storm_event_types"])
    flood_county = set(meth["hazards"]["flood"]["county_event_types"])
    flood_zone = set(meth["hazards"]["flood"]["zone_event_types"])
    events = sorted(events, key=lambda e: (e.date, e.event_id))
    passes = sorted(passes, key=lambda p: (p.date, p.storm_id))
    station_names = {s.id: s.name for s in hub.stations}
    out: list[PeriodMetric] = []

    for p in periods:
        ghcn_through = {sid: src.ghcn.get(sid) for sid in station_names}
        any_station_through = max((d for d in ghcn_through.values() if d), default=None)

        def station_metric(metric: str, element: str, label: str, threshold: int, unit_fn) -> PeriodMetric:
            if any_station_through is None or any_station_through < p.last_day:
                # partial period: never a value, but keep the dated days seen so far (used by "What changed")
                sid = next((s for s in station_names if any(element in obs.get(s, {}).get(d, {}) for d in p.days())), None)
                ev = [] if sid is None else [{"date": d.isoformat(), **unit_fn(obs[sid][d][element]), "station": sid, "partial": True}
                                             for d in p.days() if element in obs[sid].get(d, {}) and obs[sid][d][element] >= threshold]
                return PeriodMetric(hub.id, metric, p, None, False, station_id=sid, evidence=ev,
                                    reason="period not complete in the station data yet")
            sid, cov, covs = _choose_station(hub, obs, element, p, min_cov)
            if sid is None:
                return PeriodMetric(hub.id, metric, p, None, False, coverage=round(cov, 3),
                                    reason=_low_coverage_reason(label, covs))
            days = obs[sid]
            ev = [{"date": d.isoformat(), **unit_fn(days[d][element]), "station": sid}
                  for d in p.days() if element in days.get(d, {}) and days[d][element] >= threshold]
            return PeriodMetric(hub.id, metric, p, len(ev), True, coverage=round(cov, 3), station_id=sid, evidence=ev)

        snow = station_metric("snow_days", "snow", "snowfall", snow_min,
                              lambda v: {"snow_in": round(v / 25.4, 1)})
        out.append(snow)
        out.append(station_metric("heat", "tmax", "temperature", tmax_min,
                                  lambda v: {"tmax_f": round(v / 10 * 9 / 5 + 32)}))
        # secondary, never scored: independent cross-check on flood reports (D27)
        out.append(station_metric("heavy_rain_days", "prcp", "rainfall", rain_min,
                                  lambda v: {"rain_in": round(v / 254, 2)}))

        # Winter = snow days (station) UNION winter-storm report days (zone). Requires sufficient snow data.
        if not snow.sufficient and snow.reason and snow.reason.startswith("period not complete"):
            by_day = {e["date"]: [f'{e["snow_in"]} in snow at {e["station"]}'] for e in snow.evidence}
            for e in events:
                if e.event_type in winter_types and e.area == "zone" and p.contains(e.date):
                    by_day.setdefault(e.date.isoformat(), []).append(f"{e.event_type} report, {e.area_label}, event {e.event_id}")
            out.append(PeriodMetric(hub.id, "winter", p, None, False, reason=snow.reason,
                                    evidence=[{"date": d, "sources": v, "partial": True} for d, v in sorted(by_day.items())]))
        elif not snow.sufficient:
            out.append(PeriodMetric(hub.id, "winter", p, None, False, coverage=snow.coverage,
                                    reason=(snow.reason or "") + " (winter needs station snowfall; storm reports alone are not used)"))
        elif src.storm_events < p.last_day:
            out.append(PeriodMetric(hub.id, "winter", p, None, False, reason="period not complete in Storm Events yet"))
        else:
            by_day: dict[str, list[str]] = {e["date"]: [f'{e["snow_in"]} in snow at {e["station"]}'] for e in snow.evidence}
            for e in events:
                if e.event_type in winter_types and e.area == "zone" and p.contains(e.date):
                    by_day.setdefault(e.date.isoformat(), []).append(f"{e.event_type} report, {e.area_label}, event {e.event_id}")
            ev = [{"date": d, "sources": s} for d, s in sorted(by_day.items())]
            out.append(PeriodMetric(hub.id, "winter", p, len(ev), True, coverage=snow.coverage,
                                    station_id=snow.station_id, evidence=ev))

        # Flood = distinct begin days of county Flood/Flash Flood or zone Coastal Flood reports.
        flood_partial = src.storm_events < p.last_day
        if True:
            by_day = {}
            for e in events:
                if p.contains(e.date) and ((e.area == "county" and e.event_type in flood_county)
                                           or (e.area == "zone" and e.event_type in flood_zone)):
                    by_day.setdefault(e.date.isoformat(), []).append(f"{e.event_type} report, {e.area_label}, event {e.event_id}")
            ev = [{"date": d, "sources": s} for d, s in sorted(by_day.items())]
            if flood_partial:
                out.append(PeriodMetric(hub.id, "flood", p, None, False, reason="period not complete in Storm Events yet",
                                        evidence=[e | {"partial": True} for e in ev]))
            else:
                out.append(PeriodMetric(hub.id, "flood", p, len(ev), True, coverage=1.0, evidence=ev))

        # Hurricane = distinct storms passing within the radius (closest approach dated within the period).
        if src.hurdat < p.last_day:
            out.append(PeriodMetric(hub.id, "hurricane", p, None, False,
                                    reason="hurricane best-track data not yet published for this period"))
        else:
            ev = [{"date": t.date.isoformat(), "storm": f"{t.name.title()} ({t.storm_id})",
                   "distance_mi": t.distance_mi, "wind_kt": t.wind_kt} for t in passes if p.contains(t.date)]
            out.append(PeriodMetric(hub.id, "hurricane", p, len(ev), True, coverage=1.0, evidence=ev))
    return out


ZERO_SNOW_METRICS = ("snow_days", "winter")


def zero_snow_note(n_winters: int) -> str:
    return f"No snowfall recorded and no winter reports in {n_winters} years; treated as zero"


def apply_zero_snow_evidence(cfg: Config, hub: Hub, obs: StationObs, events: Iterable[HubEvent],
                             metrics: list[PeriodMetric]) -> dict | None:
    """D25: missing snow data counts as zero ONLY with positive evidence that it does not snow at the hub.

    Qualifies when (1) every quality-checked snowfall reading at any of the hub's stations in the window is 0,
    (2) at least one complete winter season was fully recorded (so the zeros are a real record, not an empty file),
    and (3) the hub's forecast zones have no winter-storm, ice-storm, blizzard or heavy-snow reports in the window.
    Then complete snow/winter periods that lack coverage get value 0, labeled; incomplete periods stay insufficient.
    Mutates `metrics`; returns the evidence for the manifest, or None if the hub does not qualify.
    """
    winter_types = set(cfg.methodology["hazards"]["winter"]["storm_event_types"])
    readings = [day["snow"] for sid in {s.id for s in hub.stations} for day in obs.get(sid, {}).values() if "snow" in day]
    reports = [e for e in events if e.event_type in winter_types and e.area == "zone"]
    seasons = [m for m in metrics if m.metric == "snow_days" and m.period.kind == "winter"
               and not (m.reason or "").startswith("period not complete")]
    recorded = [m for m in seasons if m.sufficient]
    if not readings or any(v > 0 for v in readings) or reports or not recorded:
        return None
    note = zero_snow_note(len(seasons))
    changed = 0
    for m in metrics:
        if m.metric in ZERO_SNOW_METRICS and not m.sufficient and not (m.reason or "").startswith("period not complete"):
            m.value, m.sufficient, m.basis, m.reason, m.evidence = 0, True, "zero_by_evidence", note, []
            changed += 1
    return {"note": note, "snowfall_readings": len(readings), "readings_above_zero": 0,
            "winter_reports": 0, "seasons_fully_recorded": len(recorded), "seasons_in_window": len(seasons),
            "periods_treated_as_zero": changed}
