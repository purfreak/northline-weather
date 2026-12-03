"""Canonical queries (Priya: same question, same list) and the number-grounding check."""
import pytest

from core.grounding import allowed_numbers, ground, ungrounded
from core.query import QueryError, canonicalize, decode, describe_changes


def test_equivalent_requests_canonicalize_identically(cfg, window):
    a = canonicalize({"hazards": ["heat", "winter"], "region": "midwest"}, cfg, window)
    b = canonicalize({"hazards": ["winter", "heat", "heat"], "weights": {"winter": 1.0},
                      "hubs": ["kansas_city", "chicago", "minneapolis", "columbus"],
                      "period": {"kind": "year", "start": 2016, "end": 2025}}, cfg, window)
    assert a == b and a.encode() == b.encode()
    assert a.region == "midwest"


def test_link_roundtrip(cfg, window):
    a = canonicalize({"hazards": ["flood"], "hubs": ["miami", "houston"]}, cfg, window)
    assert canonicalize(decode(a.encode()), cfg, window) == a


@pytest.mark.parametrize("raw,msg", [
    ({"hubs": ["boston"]}, "not a Northline hub"),
    ({"hazards": ["tornado"]}, "unknown hazard"),
    ({"weights": {"winter": 0}}, "above 0"),
    ({"weights": {"winter": 50}}, "at most"),
    ({"period": {"start": 1980}}, "history starts"),
    ({"view": "explain", "hub": "paris"}, "not a Northline hub"),
])
def test_invalid_queries_are_rejected(cfg, window, raw, msg):
    with pytest.raises(QueryError, match=msg):
        canonicalize(raw, cfg, window)


def test_follow_up_changes_are_described(cfg, window):
    old = canonicalize({}, cfg, window)
    new = canonicalize({"hazards": ["winter", "hurricane", "flood"]}, cfg, window)
    assert describe_changes(old, new, cfg) == ["Removed: Heat"]
    w2 = canonicalize({"hazards": ["winter", "hurricane", "flood"], "weights": {"winter": 2}}, cfg, window)
    assert describe_changes(new, w2, cfg) == ["Weight: Winter ×1 → ×2"]


RESULT = {"rows": [{"name": "Dallas", "hazards": {"heat": {"mean_per_period": 23.4, "rank_of_all": 1,
          "vs_next": {"name": "Houston", "ratio": 2.6, "diff": 14.4}}}, "score": 48.5}],
          "period": {"label": "1996–2025"}, "label": "winter 2024–25", "total_display": "$1,250.5K"}


def test_quoted_tool_numbers_pass():
    allowed = allowed_numbers([RESULT])
    text = ("Dallas averages 23.4 heat days a year over 1996–2025, 2.6× Houston and 14.4 more. "
            "In winter 2024–25 it was first. Damage reported: $1,250.5K.")
    clean, removed = ground(text, allowed)
    assert removed == [] and clean == text


def test_model_computed_or_invented_numbers_are_stripped():
    allowed = allowed_numbers([RESULT])
    text = "Dallas averages 23.4 heat days a year. That is 2.5× the next hub. Flooding cost $3.1M last year."
    clean, removed = ground(text, allowed)
    assert clean == "Dallas averages 23.4 heat days a year."
    assert len(removed) == 2
    assert ungrounded("That is 2.5× the next hub.", allowed) == ["2.5"]


def test_numbers_from_the_users_question_are_allowed():
    allowed = allowed_numbers([RESULT], "how did they do in 2019?")
    assert ground("In 2019 Dallas ranked 1.", allowed)[1] == []


def test_equivalent_number_forms_match():
    allowed = allowed_numbers([{"v": 12, "w": 0.5}])
    assert ungrounded("12.0 days, 12 days, .5 and 0.50", allowed) == []


def test_winter_only_question_defaults_to_winter_seasons(cfg, window):
    """D24: 'worst in winter' means Nov-Mar seasons unless the caller asks for calendar years."""
    from core.query import canonicalize
    assert canonicalize({"hazards": ["winter"], "region": "midwest"}, cfg, window).period.kind == "winter"
    assert canonicalize({"hazards": ["winter"], "period": {"kind": "year"}}, cfg, window).period.kind == "year"
    assert canonicalize({"hazards": ["winter", "heat"]}, cfg, window).period.kind == "year"
    assert canonicalize({}, cfg, window).period.kind == "year"



def test_model_period_with_only_start_or_end_is_rejected_not_guessed(cfg, window):
    """Live eval 2026-12-03: the model's {kind: year, start: 1996} became the single year 1996 instead of the window.
    At the tool boundary both are required (the REST API keeps start-only = one period for people)."""
    import pytest
    from agent.tools import to_query
    from core.query import QueryError
    for p in ({"kind": "year", "start": 1996}, {"kind": "year", "end": 2025}):
        with pytest.raises(QueryError, match="both period start and end"):
            to_query("rank_hubs", {"hazards": ["flood"], "period": p}, cfg, window)
    one = to_query("rank_hubs", {"hazards": ["flood"], "period": {"kind": "year", "start": 2020, "end": 2020}}, cfg, window)
    assert (one.period.start, one.period.end) == (2020, 2020)
    assert to_query("rank_hubs", {"hazards": ["flood"], "period": {"kind": "year"}}, cfg, window).period.end == window["years"][1]



def test_tool_schema_requires_both_years_when_a_period_is_given(cfg, window):
    from agent.tools import tool_specs
    for spec in tool_specs(cfg, window):
        period = spec["parameters"]["properties"].get("period")
        if period:
            assert period["required"] == ["kind", "start", "end"]
            assert "period" not in spec["parameters"].get("required", [])     # omitting it still means the default
