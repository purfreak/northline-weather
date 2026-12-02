"""Hazard counting and coverage, including Rob's Los Angeles case and the no-"reports only" rule."""
import datetime as dt

from core.hazards import HubEvent, SourceCoverage, compute_period_metrics
from core.periods import Period

from .conftest import daily, make_hub

Y2025 = Period("year", 2025)
W2024 = Period("winter", 2024)
THROUGH = dt.date(2026, 11, 1)


def src(*stations):
    return SourceCoverage(ghcn={s: THROUGH for s in stations}, storm_events=THROUGH, hurdat=THROUGH)


def metric(ms, name, period):
    return next(m for m in ms if m.metric == name and m.period == period)


def test_rob_los_angeles_case_blank_snow_is_insufficient_not_zero(cfg):
    """Last year's sheet counted blanks as zero, so LA was 'safest for snow'. Here the station reports
    temperature every day but no snowfall at all: snow must be insufficient, never 0."""
    hub = make_hub(stations=("LAX",))
    obs = {"LAX": daily(dt.date(2025, 1, 1), dt.date(2025, 12, 31), tmax=220)}  # no 'snow' key at all
    ms = compute_period_metrics(cfg, hub, obs, [], [], src("LAX"), [Y2025, W2024])
    snow = metric(ms, "snow_days", Y2025)
    assert snow.value is None and not snow.sufficient
    assert "insufficient snowfall data" in snow.reason
    assert not metric(ms, "winter", W2024).sufficient
    assert metric(ms, "heat", Y2025).sufficient   # other elements are unaffected


def test_fallback_station_fills_gap_and_is_recorded(cfg):
    hub = make_hub(stations=("LAX", "UCLA"))
    obs = {"LAX": daily(dt.date(2025, 1, 1), dt.date(2025, 12, 31), tmax=220),
           "UCLA": daily(dt.date(2025, 1, 1), dt.date(2025, 12, 31), snow=0, tmax=230)}
    ms = compute_period_metrics(cfg, hub, obs, [], [], src("LAX", "UCLA"), [Y2025])
    snow = metric(ms, "snow_days", Y2025)
    assert snow.sufficient and snow.value == 0 and snow.station_id == "UCLA"
    assert metric(ms, "heat", Y2025).station_id == "LAX"   # primary still used where it qualifies


def test_coverage_threshold_and_no_station_mixing(cfg):
    hub = make_hub(stations=("A", "B"))
    days = list(Y2025.days())
    a = {d: {"snow": 30} for d in days[: int(0.89 * 365)]}            # 89 %: below threshold
    b = {d: {"snow": 0} for d in days}                                  # complete, never snows
    ms = compute_period_metrics(cfg, hub, {"A": a, "B": b}, [], [], src("A", "B"), [Y2025])
    snow = metric(ms, "snow_days", Y2025)
    # A's 324 snowy days are NOT mixed in; the whole period comes from B
    assert snow.station_id == "B" and snow.value == 0
    a90 = {d: {"snow": 30} for d in days[: 329]}                        # 329/365 = 90.1 %
    ms = compute_period_metrics(cfg, hub, {"A": a90, "B": b}, [], [], src("A", "B"), [Y2025])
    assert metric(ms, "snow_days", Y2025).station_id == "A"


def test_snow_and_heat_thresholds(cfg):
    hub = make_hub(stations=("S",))
    obs = {"S": daily(dt.date(2025, 1, 1), dt.date(2025, 12, 31), snow=0, tmax=200)}
    obs["S"][dt.date(2025, 1, 5)] = {"snow": 25, "tmax": 0}    # 1.0 in -> counts
    obs["S"][dt.date(2025, 1, 6)] = {"snow": 24, "tmax": 0}    # just under -> not
    obs["S"][dt.date(2025, 7, 1)] = {"snow": 0, "tmax": 378}   # 100 F -> counts
    obs["S"][dt.date(2025, 7, 2)] = {"snow": 0, "tmax": 377}   # 99.9 F -> not
    ms = compute_period_metrics(cfg, hub, obs, [], [], src("S"), [Y2025])
    assert metric(ms, "snow_days", Y2025).value == 1
    assert metric(ms, "heat", Y2025).value == 1
    assert metric(ms, "heat", Y2025).evidence[0]["tmax_f"] == 100


def test_winter_without_snow_data_is_insufficient_even_with_reports(cfg):
    """D19: no silent 'reports only' fallback."""
    hub = make_hub(stations=("S",))
    obs = {"S": daily(W2024.first_day, W2024.last_day, tmax=0)}       # no snowfall recorded
    ev = [HubEvent(1, dt.date(2025, 1, 10), "Winter Storm", "zone", "CA-Z041")]
    ms = compute_period_metrics(cfg, hub, obs, ev, [], src("S"), [W2024])
    w = metric(ms, "winter", W2024)
    assert not w.sufficient and w.value is None
    assert "storm reports alone are not used" in w.reason


def test_winter_union_counts_each_day_once_and_respects_season(cfg):
    hub = make_hub(stations=("S",))
    obs = {"S": daily(dt.date(2024, 1, 1), dt.date(2025, 12, 31), snow=0, tmax=0)}
    obs["S"][dt.date(2025, 1, 10)] = {"snow": 50, "tmax": 0}
    ev = [HubEvent(1, dt.date(2025, 1, 10), "Winter Storm", "zone", "CA-Z041"),   # same day as snow
          HubEvent(2, dt.date(2025, 2, 3), "Ice Storm", "zone", "CA-Z041"),
          HubEvent(3, dt.date(2025, 4, 2), "Winter Storm", "zone", "CA-Z041"),     # April: not winter season
          HubEvent(4, dt.date(2025, 2, 4), "Flood", "county", "county 06037")]     # not a winter type
    ms = compute_period_metrics(cfg, hub, obs, ev, [], src("S"), [W2024, Y2025])
    w = metric(ms, "winter", W2024)
    assert w.value == 2
    assert len(w.evidence[0]["sources"]) == 2      # 10 Jan: snow + report, one day
    assert metric(ms, "winter", Y2025).value == 3  # the calendar year includes April
    assert metric(ms, "flood", Y2025).value == 1


def test_incomplete_period_is_insufficient(cfg):
    hub = make_hub(stations=("S",))
    obs = {"S": daily(dt.date(2026, 1, 1), dt.date(2026, 11, 1), snow=0, tmax=0)}
    ms = compute_period_metrics(cfg, hub, obs, [], [], src("S"), [Period("year", 2026)])
    for m in ms:
        assert not m.sufficient and m.value is None
