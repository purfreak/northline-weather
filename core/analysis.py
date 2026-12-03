"""Deterministic answers: rank, explain, hub detail, reported damage. Pure functions over a metric source.

Every number a user can see is computed here (never by the LLM), rounded here, and returned ready to quote,
including comparisons such as "2.5x the next hub" (D20), so the narrative can cite them and pass grounding.

Scoring (D9, D17): per hazard, score = 100 x hub mean / max mean among ALL hubs with sufficient data for the
same window. The baseline never depends on which hubs a question lists, so a hub's score is the same in every
view; filters only choose which hubs are shown. Composite = weighted mean of hazard scores.
Ordering: composite rounded to 0.1 (desc), then hub name. Same input -> same output, always.
"""
from __future__ import annotations

import datetime as dt
import statistics
from decimal import ROUND_HALF_UP, Decimal
from typing import Protocol

from core.config import Config
from core.periods import Period, winter_of
from core.query import PeriodRange, Query


class MetricSource(Protocol):
    def periods(self, hub_id: str, metric: str, kind: str, start: int, end: int) -> list: ...
    def evidence(self, hub_id: str, metric: str, period_key: str) -> list[dict]: ...
    def damage_events(self, hub_ids: tuple[str, ...], first: str, last: str) -> list[tuple]: ...
    def stations(self, hub_id: str) -> list[dict]: ...


def rnd(x: float | None, nd: int = 1) -> float | None:
    """Conventional half-up rounding used for every displayed number."""
    if x is None:
        return None
    q = Decimal(1).scaleb(-nd)
    return float(Decimal(repr(x)).quantize(q, rounding=ROUND_HALF_UP))


def _ratio(a: float, b: float) -> float | None:
    return rnd(a / b) if b else None


# ---------------------------------------------------------------------------------------------- summaries
def reporting_flag(src, hub_id: str, hazard: str) -> dict | None:
    """The reporting-change flag (D27) for this hub and hazard, as shown wherever the figure appears."""
    for f in (getattr(src, "meta", None) or {}).get("reporting_change_flags", []):
        if f["hub"] == hub_id and f["hazard"] == hazard:
            return {k: f[k] for k in ("hub", "name", "hazard", "tag", "detail", "step_year", "before_step", "after_step", "rank_before_step",
                                      "n_ranked_before_step", "control_early", "control_late", "known_cause")}
    return None


def cross_check(src, cfg: Config, hub_id: str, pr) -> dict:
    """Heavy-rain days next to flood days: independent of reporting, never scored (D27)."""
    s = summarize(src, cfg, hub_id, "heavy_rain_days", pr)
    m = cfg.methodology["metrics"]["heavy_rain_days"]
    return {"label": m["label"], "unit": m["unit"], "mean_per_period": s["mean"], "total": s["total"],
            "n_valid": s["n_valid"], "n_total": s["n_total"], "in_score": False}


def summarize(src: MetricSource, cfg: Config, hub_id: str, metric: str, pr: PeriodRange) -> dict:
    rows = src.periods(hub_id, metric, pr.kind, pr.start, pr.end)
    valid = [r for r in rows if r.sufficient]
    n_total = pr.n_periods
    share = float(cfg.methodology["coverage"]["min_valid_period_share"])
    sufficient = bool(valid) and (len(valid) == n_total if n_total == 1 else len(valid) / n_total >= share)
    mean = sum(r.value for r in valid) / len(valid) if valid else None
    insufficient = [{"period": Period(pr.kind, r.start_year).label, "reason": r.reason} for r in rows if not r.sufficient]
    missing = n_total - len(rows)
    assumed = [r for r in valid if r.basis == "zero_by_evidence"]
    out = {"mean_exact": mean, "mean": rnd(mean), "total": sum(r.value for r in valid) if valid else None,
           "n_valid": len(valid), "n_total": n_total, "sufficient": sufficient,
           "insufficient_periods": insufficient,
           "n_treated_as_zero": len(assumed),
           "treated_as_zero_note": (f"{assumed[0].reason} ({len(assumed)} of {n_total} periods)") if assumed else None}
    if missing:
        out["insufficient_periods"].append({"period": f"{missing} period(s)", "reason": "not in the snapshot"})
    return out


def _order(items: list[tuple[str, float]], names: dict[str, str]) -> list[str]:
    """Deterministic order: value rounded to 0.1 descending, then hub name."""
    return [h for h, _ in sorted(items, key=lambda t: (-rnd(t[1]), names[t[0]]))]


# ---------------------------------------------------------------------------------------------- ranking
def rank(src: MetricSource, cfg: Config, q: Query) -> dict:
    names = {h.id: h.name for h in cfg.hubs}
    all_ids = [h.id for h in cfg.hubs]
    weights = q.weight_map
    pr = q.period
    assert pr is not None

    per: dict[str, dict[str, dict]] = {h: {} for h in all_ids}
    baselines = {}
    hazard_rank: dict[str, dict] = {}
    for hz in q.hazards:
        for h in all_ids:
            per[h][hz] = summarize(src, cfg, h, hz, pr)
        ok = [(h, per[h][hz]["mean_exact"]) for h in all_ids if per[h][hz]["sufficient"]]
        top = max((m for _, m in ok), default=0.0)
        order = _order(ok, names)
        means = [m for _, m in ok]
        med = statistics.median(means) if means else None
        baselines[hz] = {"hub": order[0] if order and top > 0 else None,
                         "name": names[order[0]] if order and top > 0 else None,
                         "mean": rnd(top), "unit": cfg.hazard(hz)["unit"], "n_hubs": len(ok)}
        for i, h in enumerate(order):
            m = per[h][hz]["mean_exact"]
            nxt = order[i + 1] if i + 1 < len(order) else None
            nm = per[nxt][hz]["mean_exact"] if nxt else None
            per[h][hz].update({
                "score_exact": 100 * m / top if top else 0.0,
                "rank_of_all": i + 1,
                "vs_next": {"hub": nxt, "name": names[nxt], "mean": rnd(nm), "ratio": _ratio(m, nm),
                            "diff": rnd(m - nm)} if nxt else None,
                "vs_median": {"median": rnd(med), "ratio": _ratio(m, med), "diff": rnd(m - med)},
            })
        hazard_rank[hz] = order

    wsum = sum(weights[hz] for hz in q.hazards)
    complete = [h for h in all_ids if all(per[h][hz]["sufficient"] for hz in q.hazards)]
    comp = {h: sum(weights[hz] * per[h][hz]["score_exact"] for hz in q.hazards) / wsum for h in complete}
    order_all = _order(list(comp.items()), names)
    med_comp = statistics.median(comp.values()) if comp else None
    listed = [h for h in order_all if h in q.hubs]

    rows = []
    for i, h in enumerate(listed):
        nxt = listed[i + 1] if i + 1 < len(listed) else None
        contrib = {}
        for hz in q.hazards:
            s = per[h][hz]
            c = weights[hz] * s["score_exact"] / wsum
            contrib[hz] = {
                "label": cfg.hazard(hz)["label"], "unit": cfg.hazard(hz)["unit"],
                "mean_per_period": s["mean"], "total": s["total"], "n_valid": s["n_valid"], "n_total": s["n_total"],
                "score": rnd(s["score_exact"]), "weight": weights[hz], "contribution": rnd(c),
                "share_pct": rnd(100 * c / comp[h], 0) if comp[h] else 0.0,
                "rank_of_all": s["rank_of_all"], "vs_next": s["vs_next"], "vs_median": s["vs_median"],
                "insufficient_periods": s["insufficient_periods"],
                "n_treated_as_zero": s["n_treated_as_zero"], "treated_as_zero_note": s["treated_as_zero_note"],
                "reporting_change": reporting_flag(src, h, hz),
            }
        rows.append({
            "rank": i + 1, "rank_of_all": order_all.index(h) + 1, "hub": h, "name": names[h],
            "score": rnd(comp[h]), "hazards": contrib,
            "vs_next": {"hub": nxt, "name": names[nxt], "score": rnd(comp[nxt]), "ratio": _ratio(comp[h], comp[nxt]),
                        "diff": rnd(comp[h] - comp[nxt])} if nxt else None,
            "vs_median": {"median": rnd(med_comp), "ratio": _ratio(comp[h], med_comp), "diff": rnd(comp[h] - med_comp)},
            **({"cross_checks": {"heavy_rain_days": cross_check(src, cfg, h, pr)}} if "flood" in q.hazards else {}),
        })

    not_ranked = []
    for h in (x for x in all_ids if x in q.hubs and x not in comp):
        miss = [{"hazard": hz, "label": cfg.hazard(hz)["label"], "n_valid": per[h][hz]["n_valid"],
                 "n_total": per[h][hz]["n_total"], "periods": per[h][hz]["insufficient_periods"]}
                for hz in q.hazards if not per[h][hz]["sufficient"]]
        not_ranked.append({"hub": h, "name": names[h], "insufficient": miss,
                           "available": {hz: per[h][hz]["mean"] for hz in q.hazards if per[h][hz]["sufficient"]}})
    return {
        "view": "ranking", "period": {"kind": pr.kind, "start": pr.start, "end": pr.end, "label": pr.label(),
                                      "n_periods": pr.n_periods},
        "hazards": list(q.hazards), "weights": weights, "n_hubs_listed": len(q.hubs), "n_hubs_all": len(all_ids),
        "baselines": baselines, "rows": rows, "not_ranked": not_ranked,
        "hazard_order_all": {hz: [names[h] for h in o] for hz, o in hazard_rank.items()},
    }


# ---------------------------------------------------------------------------------------------- explain
def explain(src: MetricSource, cfg: Config, q: Query) -> dict:
    """Why a hub ranks where it does, against all hubs: contributions, per-hazard ranks and comparisons,
    what its rank would be without each hazard, and its worst periods for the top driver."""
    assert q.hub and q.period
    full = Query("ranking", q.hazards, q.weights, tuple(h.id for h in cfg.hubs), None, q.period)
    r = rank(src, cfg, full)
    row = next((x for x in r["rows"] if x["hub"] == q.hub), None)
    name = cfg.hubs_by_id[q.hub].name
    if row is None:
        nr = next(x for x in r["not_ranked"] if x["hub"] == q.hub)
        return {"view": "explain", "hub": q.hub, "name": name, "ranked": False, "not_ranked": nr,
                "period": r["period"], "baselines": r["baselines"]}
    drivers = sorted(row["hazards"].items(), key=lambda kv: (-kv[1]["contribution"], kv[0]))
    without = {}
    if len(q.hazards) > 1:
        for hz in q.hazards:
            rest = tuple(h for h in q.hazards if h != hz)
            alt = rank(src, cfg, Query("ranking", rest, tuple((h, w) for h, w in q.weights if h != hz),
                                       full.hubs, None, q.period))
            pos = next((x["rank_of_all"] for x in alt["rows"] if x["hub"] == q.hub), None)
            without[hz] = {"label": cfg.hazard(hz)["label"], "rank_of_all": pos}
    top_hz = drivers[0][0]
    pr = q.period
    per_periods = [p for p in src.periods(q.hub, top_hz, pr.kind, pr.start, pr.end) if p.sufficient]
    worst = sorted(per_periods, key=lambda p: (-p.value, p.start_year))[:3]
    return {
        "view": "explain", "hub": q.hub, "name": name, "ranked": True, "period": r["period"],
        "rank_of_all": row["rank_of_all"], "n_ranked": len(r["rows"]), "score": row["score"],
        "vs_next": row["vs_next"], "vs_median": row["vs_median"],
        "drivers": [{"hazard": hz, **d} for hz, d in drivers],
        "top_driver": {"hazard": top_hz, "label": cfg.hazard(top_hz)["label"],
                       "share_pct": drivers[0][1]["share_pct"],
                       "worst_periods": [{"period": Period(pr.kind, p.start_year).label, "value": p.value,
                                          "unit": cfg.hazard(top_hz)["unit"]} for p in worst]},
        "rank_without": without, "baselines": r["baselines"], "weights": r["weights"],
        "cross_checks": {"heavy_rain_days": cross_check(src, cfg, q.hub, pr)} if "flood" in q.hazards else {},
    }


# ---------------------------------------------------------------------------------------------- hub detail
def hub_detail(src: MetricSource, cfg: Config, q: Query) -> dict:
    """Exact counts for one hub, metric and period range; for a single period, the dated evidence too."""
    assert q.hub and q.metric and q.period
    pr = q.period
    label = (cfg.methodology["metrics"][q.metric] if q.metric in cfg.methodology["metrics"]
             else cfg.hazard(q.metric))
    st_names = {s["id"]: s["name"] for s in src.stations(q.hub)}
    primary = next((s["id"] for s in src.stations(q.hub) if s["rank"] == 0), None)
    rows = []
    for p in src.periods(q.hub, q.metric, pr.kind, pr.start, pr.end):
        per = Period(pr.kind, p.start_year)
        rows.append({"period": per.label, "value": p.value if p.sufficient else None, "sufficient": p.sufficient,
                     "treated_as_zero": p.basis == "zero_by_evidence",
                     "coverage_pct": rnd(100 * p.coverage, 1) if p.coverage is not None else None,
                     "station": st_names.get(p.station_id, p.station_id) if p.station_id else None,
                     "station_id": p.station_id, "fallback_station": bool(p.station_id and p.station_id != primary),
                     "reason": p.reason if (not p.sufficient or p.basis != "observed") else None})
    s = summarize(src, cfg, q.hub, q.metric, pr)
    out = {"view": "hub_detail", "hub": q.hub, "name": cfg.hubs_by_id[q.hub].name, "metric": q.metric,
           "label": label["label"], "unit": label["unit"], "definition": " ".join(label["definition"].split()),
           "period": {"kind": pr.kind, "start": pr.start, "end": pr.end, "label": pr.label()},
           "periods": rows, "summary": {k: s[k] for k in ("mean", "total", "n_valid", "n_total", "sufficient", "n_treated_as_zero",
                                                    "treated_as_zero_note")}}
    if q.metric in cfg.methodology["hazards"]:
        out["reporting_change"] = reporting_flag(src, q.hub, q.metric)
    if q.metric == "flood":
        # heavy-rain days per period next to flood days (D27)
        rain = {p.start_year: p.value if p.sufficient else None
                for p in src.periods(q.hub, "heavy_rain_days", pr.kind, pr.start, pr.end)}
        for row, p in zip(rows, src.periods(q.hub, q.metric, pr.kind, pr.start, pr.end)):
            row["heavy_rain_days"] = rain.get(p.start_year)
        out["cross_checks"] = {"heavy_rain_days": cross_check(src, cfg, q.hub, pr)}
    if pr.n_periods == 1 and rows and rows[0]["sufficient"]:
        out["value"] = rows[0]["value"]
        out["days"] = src.evidence(q.hub, q.metric, Period(pr.kind, pr.start).key)
    elif pr.n_periods == 1:
        out["value"] = None
    return out


# ---------------------------------------------------------------------------------------------- damage
def _usd(x: float) -> str:
    for div, suf in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if x >= div:
            return f"${rnd(x / div)}{suf}"
    return f"${int(x)}"


def damage(src: MetricSource, cfg: Config, q: Query) -> dict:
    """Reported property damage (Storm Events) per hub and hazard. Separate from, and never part of, the score."""
    assert q.period
    pr = q.period
    first = Period(pr.kind, pr.start).first_day.isoformat()
    last = Period(pr.kind, pr.end).last_day.isoformat()
    types = cfg.methodology["damage"]["hazard_event_types"]
    type_to_hz = {t: hz for hz, ts in types.items() if hz in q.hazards for t in ts}
    agg: dict[tuple[str, str], dict] = {}
    for hub_id, etype, dmg, date in src.damage_events(q.hubs, first, last):
        hz = type_to_hz.get(etype)
        if not hz:
            continue
        if pr.kind == "winter" and not (pr.start <= (winter_of(dt.date.fromisoformat(date)) or -1) <= pr.end):
            continue  # Apr-Oct dates inside the calendar span are not part of any winter
        a = agg.setdefault((hub_id, hz), {"n_events": 0, "n_with_estimate": 0, "total_usd": 0.0})
        a["n_events"] += 1
        if dmg is not None:
            a["n_with_estimate"] += 1
            a["total_usd"] += dmg
    names = {h.id: h.name for h in cfg.hubs}
    rows = []
    for h in q.hubs:
        per_hz = {}
        for hz in q.hazards:
            a = agg.get((h, hz), {"n_events": 0, "n_with_estimate": 0, "total_usd": 0.0})
            per_hz[hz] = {**a, "n_without_estimate": a["n_events"] - a["n_with_estimate"],
                          "total_display": _usd(a["total_usd"]), "per_period_display": _usd(a["total_usd"] / pr.n_periods)}
        total = sum(v["total_usd"] for v in per_hz.values())
        rows.append({"hub": h, "name": names[h], "total_usd": total, "total_display": _usd(total),
                     "per_period_display": _usd(total / pr.n_periods), "hazards": per_hz})
    rows.sort(key=lambda r: (-r["total_usd"], r["name"]))
    return {"view": "damage", "period": {"kind": pr.kind, "start": pr.start, "end": pr.end, "label": pr.label(),
                                         "n_periods": pr.n_periods},
            "hazards": list(q.hazards), "rows": rows,
            "caveat": " ".join(cfg.methodology["damage"]["caveat"].split())}


def run(src: MetricSource, cfg: Config, q: Query) -> dict:
    return {"ranking": rank, "explain": explain, "hub_detail": hub_detail, "damage": damage}[q.view](src, cfg, q)
