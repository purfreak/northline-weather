"""Reporting-change check (D27): flags a jump in reported counts that the independent station measure does not show."""
from core.hazards import PeriodMetric
from core.periods import Period
from core.reporting import detect, step_year

YEARS = range(1996, 2026)


def series(hub, metric, values):
    return [PeriodMetric(hub, metric, Period("year", y), v, True) for y, v in zip(YEARS, values)]


def flat(v):
    return [v] * 30


def stepped(before, after, at=2015):
    return [before if y < at else after for y in YEARS]


def run(cfg, miami_flood, miami_rain, others=None):
    ms = series("miami", "flood", miami_flood) + series("miami", "heavy_rain_days", miami_rain)
    for hub, v in (others or {"houston": 5, "chicago": 6}).items():
        ms += series(hub, "flood", flat(v)) + series(hub, "heavy_rain_days", flat(6))
    return detect(cfg, ms, 1996, 2025)


def test_jump_in_reports_with_flat_rain_is_flagged_with_step_and_prior_rank(cfg):
    flags = run(cfg, stepped(1, 14), flat(6))
    assert [(f["hub"], f["hazard"]) for f in flags] == [("miami", "flood")]
    f = flags[0]
    assert f["step_year"] == 2015 and f["before_step"] == 1.0 and f["after_step"] == 14.0
    assert f["rank_before_step"] == 3 and f["n_ranked_before_step"] == 3     # below Chicago (6) and Houston (5)
    assert f["tag"] == "Reporting changed in 2015; see Methodology"
    assert "not comparable" in f["detail"] and "Before 2015, Miami ranked #3 of 3" in f["detail"]


def test_no_flag_when_rain_rose_too():
    """More reports AND more heavy rain is weather, not reporting."""
    from core.config import get_config
    assert run(get_config(), stepped(1, 14), stepped(4, 8)) == []            # rain +100 %


def test_thresholds_are_strict(cfg):
    assert run(cfg, stepped(2, 6, at=2011), flat(6)) == []                  # exactly 3x is not "more than 3x"
    assert run(cfg, stepped(2, 7, at=2011), flat(6)) != []                  # 3.5x
    assert run(cfg, stepped(2, 7, at=2011), stepped(6, 7.9, at=2011)) == [] # rain +32 %: weather may explain it
    assert run(cfg, stepped(2, 7, at=2011), stepped(6, 7.6, at=2011)) != [] # rain +27 %


def test_a_handful_of_reports_is_not_a_trend(cfg):
    assert run(cfg, stepped(0, 0.6, at=2011), flat(6)) == []                # 9 reports in the later half


def test_step_year_is_the_best_two_level_fit_not_the_peak():
    years = list(YEARS)
    # Miami's real flood series: the level steps in 2015, the peak years come later
    real = dict(zip(years, [0, 2, 1, 2, 2, 0, 1, 0, 1, 0, 0, 2, 2, 2, 1, 2, 1, 4, 0, 18, 10, 10, 6, 24, 21, 14, 10, 20, 13, 10]))
    assert step_year(real, years) == 2015
