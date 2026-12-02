import datetime as dt

from core.periods import Period, last_complete, periods_of, winter_of


def test_winter_spans_two_calendar_years():
    w = Period("winter", 2024)
    assert w.first_day == dt.date(2024, 11, 1)
    assert w.last_day == dt.date(2025, 3, 31)
    assert w.label == "winter 2024-25"
    assert w.n_days == 30 + 31 + 31 + 28 + 31


def test_winter_with_leap_february():
    assert Period("winter", 2023).n_days == 30 + 31 + 31 + 29 + 31


def test_winter_of_boundaries():
    assert winter_of(dt.date(2024, 10, 31)) is None
    assert winter_of(dt.date(2024, 11, 1)) == 2024
    assert winter_of(dt.date(2024, 12, 31)) == 2024
    assert winter_of(dt.date(2025, 1, 1)) == 2024     # January belongs to the winter that started in Nov 2024
    assert winter_of(dt.date(2025, 3, 31)) == 2024
    assert winter_of(dt.date(2025, 4, 1)) is None


def test_a_january_day_is_in_its_calendar_year_and_the_previous_winter():
    ps = periods_of(dt.date(2025, 1, 15))
    assert Period("year", 2025) in ps and Period("winter", 2024) in ps


def test_last_complete_periods():
    assert last_complete("year", dt.date(2026, 11, 21)) == 2025
    assert last_complete("year", dt.date(2025, 12, 31)) == 2025
    assert last_complete("winter", dt.date(2026, 11, 21)) == 2025   # winter 2025-26 ended 31 Mar 2026
    assert last_complete("winter", dt.date(2026, 3, 30)) == 2024
    assert last_complete("winter", dt.date(2026, 3, 31)) == 2025


def test_period_key_roundtrip():
    for p in (Period("year", 2025), Period("winter", 1996)):
        assert Period.from_key(p.key) == p
