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


# ---- D25: missing snow counts as zero only with positive evidence that it does not snow -----------------------
from core.hazards import apply_zero_snow_evidence  # noqa: E402

W2023 = Period("winter", 2023)
Y2026 = Period("year", 2026)   # incomplete (data through 2026-11-01)


def _no_snow_hub(snow_value=0):
    """One fully recorded winter (all readings `snow_value`), then a winter and a year with no snowfall readings."""
    obs = {"S": daily(dt.date(2023, 11, 1), dt.date(2024, 3, 31), snow=snow_value, tmax=250)
                | daily(dt.date(2024, 11, 1), dt.date(2026, 11, 1), tmax=260)}
    return make_hub(stations=("S",)), obs


def test_zero_snow_evidence_fills_missing_winters_with_labeled_zero(cfg):
    hub, obs = _no_snow_hub()
    ms = compute_period_metrics(cfg, hub, obs, [], [], src("S"), [W2023, W2024, Y2025, Y2026])
    assert not metric(ms, "winter", W2024).sufficient            # missing before the rule
    ev = apply_zero_snow_evidence(cfg, hub, obs, [], ms)
    assert ev["seasons_fully_recorded"] == 1 and ev["seasons_in_window"] == 2 and ev["readings_above_zero"] == 0
    for name, p in (("winter", W2024), ("snow_days", W2024), ("snow_days", Y2025), ("winter", Y2025)):
        m = metric(ms, name, p)
        assert (m.value, m.sufficient, m.basis) == (0, True, "zero_by_evidence")
        assert m.reason == "No snowfall recorded and no winter reports in 2 years; treated as zero"
    assert metric(ms, "winter", W2023).basis == "observed"       # recorded seasons keep their own basis
    assert not metric(ms, "snow_days", Y2026).sufficient         # incomplete periods are never filled
    assert not metric(ms, "heat", W2024).sufficient or metric(ms, "heat", W2024).basis == "observed"  # snow only


def test_any_recorded_snowfall_disqualifies(cfg):
    hub, obs = _no_snow_hub(snow_value=0)
    obs["S"][dt.date(2024, 1, 15)]["snow"] = 3                   # a trace, far below the 1-inch threshold
    ms = compute_period_metrics(cfg, hub, obs, [], [], src("S"), [W2023, W2024])
    assert apply_zero_snow_evidence(cfg, hub, obs, [], ms) is None
    assert not metric(ms, "winter", W2024).sufficient


def test_any_winter_report_in_the_zone_disqualifies(cfg):
    hub, obs = _no_snow_hub()
    reports = [HubEvent(1, dt.date(2010, 1, 5), "Ice Storm", "zone", "CA-Z041")]
    ms = compute_period_metrics(cfg, hub, obs, reports, [], src("S"), [W2023, W2024])
    assert apply_zero_snow_evidence(cfg, hub, obs, reports, ms) is None
    assert not metric(ms, "winter", W2024).sufficient


def test_no_recorded_season_means_no_evidence_rob_case_stays_insufficient(cfg):
    """Rob's Los Angeles case: no snowfall readings at all is absence of data, not evidence of no snow."""
    hub = make_hub(stations=("LAX",))
    obs = {"LAX": daily(dt.date(2023, 11, 1), dt.date(2025, 12, 31), tmax=220)}
    ms = compute_period_metrics(cfg, hub, obs, [], [], src("LAX"), [W2023, W2024, Y2025])
    assert apply_zero_snow_evidence(cfg, hub, obs, [], ms) is None
    assert all(not m.sufficient for m in ms if m.metric in ("snow_days", "winter"))


def test_heavy_rain_days_count_two_inch_days_and_follow_coverage_rules(cfg):
    hub = make_hub(stations=("S",))
    obs = {"S": daily(dt.date(2025, 1, 1), dt.date(2025, 12, 31), prcp=0, tmax=250)}
    obs["S"][dt.date(2025, 6, 1)]["prcp"] = 508      # exactly 2.0 in: counts
    obs["S"][dt.date(2025, 6, 2)]["prcp"] = 507      # just under: does not
    obs["S"][dt.date(2025, 9, 9)]["prcp"] = 1200
    ms = compute_period_metrics(cfg, hub, obs, [], [], src("S"), [Y2025])
    m = metric(ms, "heavy_rain_days", Y2025)
    assert (m.value, m.sufficient) == (2, True) and [e["date"] for e in m.evidence] == ["2025-06-01", "2025-09-09"]
    no_rain_readings = {"S": daily(dt.date(2025, 1, 1), dt.date(2025, 12, 31), tmax=250)}
    m2 = metric(compute_period_metrics(cfg, hub, no_rain_readings, [], [], src("S"), [Y2025]), "heavy_rain_days", Y2025)
    assert not m2.sufficient and m2.value is None                           # missing is never zero
