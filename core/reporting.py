"""Reporting-change check (DECISIONS D27): a hazard whose REPORTED counts jump while an independent station
measure does not is flagged, because the jump is more likely a change in how events are reported than in the weather.

Pure function over the computed period metrics of all hubs; run by the build on every refresh. Flags are stored in
the snapshot manifest, shown wherever the flagged figure appears, and diffed in What changed. The score is unchanged.
"""
from __future__ import annotations

from core.config import Config


def _rnd(x: float) -> float:
    from decimal import ROUND_HALF_UP, Decimal
    return float(Decimal(str(x)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def _yearly(metrics, hub: str, metric: str, years: range) -> dict[int, int]:
    return {m.period.start_year: m.value for m in metrics
            if m.hub_id == hub and m.metric == metric and m.period.kind == "year" and m.sufficient
            and m.period.start_year in years}


def _mean(d: dict[int, int], years) -> float | None:
    v = [d[y] for y in years if y in d]
    return sum(v) / len(v) if len(v) * 2 >= len(list(years)) else None   # same 50 % rule as everywhere


def step_year(yearly: dict[int, int], years: list[int], min_side: int = 3) -> int:
    """The year the level steps: the split giving the best two-level fit (least total squared error), with at least
    `min_side` years with data on each side. Ties go to the earlier year."""
    def sse(vals):
        if not vals:
            return 0.0
        m = sum(vals) / len(vals)
        return sum((v - m) ** 2 for v in vals)
    best, best_err = None, float("inf")
    for i in range(min_side, len(years) - min_side + 1):
        before = [yearly[y] for y in years[:i] if y in yearly]
        after = [yearly[y] for y in years[i:] if y in yearly]
        if len(before) >= min_side and len(after) >= min_side:
            err = sse(before) + sse(after)
            if err < best_err - 1e-9:
                best, best_err = years[i], err
    return best if best is not None else years[len(years) // 2]


def detect(cfg: Config, metrics: list, first_year: int, last_year: int) -> list[dict]:
    rc = cfg.methodology["reporting_change"]
    years = list(range(first_year, last_year + 1))
    half = len(years) // 2
    early, late = years[:half], years[len(years) - half:]
    names = {h.id: h.name for h in cfg.hubs}
    flags = []
    for hazard, control in rc["checks"].items():
        unit = cfg.hazard(hazard)["unit"]
        for hub in names:
            rep = _yearly(metrics, hub, hazard, range(first_year, last_year + 1))
            ctl = _yearly(metrics, hub, control, range(first_year, last_year + 1))
            re_, rl = _mean(rep, early), _mean(rep, late)
            ce, cl = _mean(ctl, early), _mean(ctl, late)
            if None in (re_, rl, ce, cl):
                continue
            late_total = sum(rep[y] for y in late if y in rep)
            ratio = rl / re_ if re_ else float("inf")
            ctl_change = abs(cl - ce) / ce if ce else (0.0 if cl == 0 else float("inf"))
            if not (ratio > rc["report_ratio_min"] and ctl_change < rc["control_change_max"]
                    and late_total >= rc["min_later_total"]):
                continue
            step = step_year(rep, years)
            # rank among all hubs on the published measure, using only the years before the step
            pre = range(first_year, step)
            means = {h: _mean(_yearly(metrics, h, hazard, pre), list(pre)) for h in names}
            ranked = sorted((h for h in names if means[h] is not None), key=lambda h: (-_rnd(means[h]), names[h]))
            before, after = _mean(rep, list(pre)), _mean(rep, list(range(step, last_year + 1)))
            hz_label = cfg.hazard(hazard)["label"].lower()
            flags.append({
                "hub": hub, "name": names[hub], "hazard": hazard, "control": control, "step_year": step,
                "early": [early[0], early[-1]], "late": [late[0], late[-1]],
                "reports_early": _rnd(re_), "reports_late": _rnd(rl), "ratio": _rnd(ratio),
                "control_early": _rnd(ce), "control_late": _rnd(cl), "control_change_pct": round(100 * (cl - ce) / ce) if ce else None,
                "before_step": _rnd(before), "after_step": _rnd(after),
                "rank_before_step": ranked.index(hub) + 1 if hub in ranked else None, "n_ranked_before_step": len(ranked),
                "tag": f"Reporting changed in {step}; see Methodology",
                "detail": (f"{names[hub]}: {hz_label} reports rose sharply from {step} ({_rnd(before)} {unit} a year "
                           f"before, {_rnd(after)} from {step} on), while heavy-rain days at the station changed by only "
                           f"{abs(round(100 * (cl - ce) / ce)) if ce else 0}% ({_rnd(ce)} a year in {early[0]}-{early[-1]}, "
                           f"{_rnd(cl)} in {late[0]}-{late[-1]}). "
                           f"{cfg.hazard(hazard)['label']} figures that include {step} onward are not comparable with "
                           f"earlier years. Before {step}, {names[hub]} ranked #{ranked.index(hub) + 1} of "
                           f"{len(ranked)} for {hz_label}." if hub in ranked else ""),
                "known_cause": rc.get("known_causes", {}).get(f"{hub}:{hazard}"),
            })
    return flags
