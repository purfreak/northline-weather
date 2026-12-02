"""Ranking: determinism, ties, fixed normalization (D17), weights, comparisons (D20), missing data."""
import json

from core import analysis as A
from core.query import canonicalize

from .conftest import FakeSource, full_source

MEANS = {
    "minneapolis": {"winter": 13, "flood": 1, "heat": 0},
    "chicago": {"winter": 11, "flood": 6, "heat": 0},
    "columbus": {"winter": 8, "flood": 2},
    "kansas_city": {"winter": 6, "flood": 3, "heat": 3},
    "denver": {"winter": 17, "flood": 1, "heat": 2},
    "dallas": {"winter": 2, "flood": 5, "heat": 24},
    "houston": {"hurricane": 0.4, "flood": 5, "heat": 9},
    "miami": {"hurricane": 0.6, "flood": 6},
}


def q(cfg, window, **raw):
    return canonicalize(raw, cfg, window)


def test_same_question_gives_identical_output(cfg, window):
    src = full_source(cfg, MEANS)
    a = A.run(src, cfg, q(cfg, window))
    b = A.run(src, cfg, q(cfg, window))
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def test_ties_break_by_name(cfg, window):
    # seattle, los_angeles, atlanta, memphis have all zeros -> same score -> alphabetical
    src = full_source(cfg, MEANS)
    rows = A.rank(src, cfg, q(cfg, window))["rows"]
    zeros = [r["name"] for r in rows if r["score"] == 0]
    assert zeros == sorted(zeros) and len(zeros) == 4


def test_fixed_normalization_scores_do_not_depend_on_listed_hubs(cfg, window):
    """D17: 'Midwest in winter' and 'all hubs in winter' give each Midwest hub the same score."""
    src = full_source(cfg, MEANS, kind="winter")
    mw = A.rank(src, cfg, q(cfg, window, hazards=["winter"], region="midwest", period={"kind": "winter"}))
    al = A.rank(src, cfg, q(cfg, window, hazards=["winter"], period={"kind": "winter"}))
    all_scores = {r["hub"]: r["score"] for r in al["rows"]}
    assert [r["hub"] for r in mw["rows"]] == ["minneapolis", "chicago", "columbus", "kansas_city"]
    for r in mw["rows"]:
        assert r["score"] == all_scores[r["hub"]]
    # Minneapolis is the worst in the Midwest but NOT 100: Denver (17) is the baseline across all hubs
    assert mw["rows"][0]["score"] == round(100 * 13 / 17, 1)
    assert mw["baselines"]["winter"]["name"] == "Denver"
    assert [r["rank"] for r in mw["rows"]] == [1, 2, 3, 4]
    assert mw["rows"][0]["rank_of_all"] == 2


def test_weights_change_scores_as_documented(cfg, window):
    src = full_source(cfg, MEANS)
    eq = A.rank(src, cfg, q(cfg, window, hazards=["winter", "heat"]))
    w2 = A.rank(src, cfg, q(cfg, window, hazards=["winter", "heat"], weights={"winter": 2}))
    s = lambda r, h: next(x for x in r["rows"] if x["hub"] == h)
    # Dallas: winter 2/17*100, heat 24/24*100
    assert s(eq, "dallas")["score"] == A.rnd((100 * 2 / 17 + 100) / 2)
    assert s(w2, "dallas")["score"] == A.rnd((2 * 100 * 2 / 17 + 100) / 3)
    assert s(w2, "denver")["rank"] < s(eq, "denver")["rank"] or s(w2, "denver")["rank"] == 1


def test_removing_a_hazard_reranks(cfg, window):
    src = full_source(cfg, MEANS)
    full = A.rank(src, cfg, q(cfg, window))
    noheat = A.rank(src, cfg, q(cfg, window, hazards=["winter", "hurricane", "flood"]))
    pos = lambda r, h: next(x["rank"] for x in r["rows"] if x["hub"] == h)
    assert pos(noheat, "dallas") > pos(full, "dallas")
    assert "heat" not in noheat["rows"][0]["hazards"]


def test_comparisons_are_precomputed(cfg, window):
    src = full_source(cfg, MEANS)
    r = A.rank(src, cfg, q(cfg, window, hazards=["heat"]))
    dallas = r["rows"][0]
    assert dallas["name"] == "Dallas"
    heat = dallas["hazards"]["heat"]
    assert heat["vs_next"]["name"] == "Houston"
    assert heat["vs_next"]["ratio"] == A.rnd(24 / 9) == 2.7
    assert heat["vs_next"]["diff"] == 15.0
    assert heat["rank_of_all"] == 1
    assert dallas["vs_next"]["ratio"] == A.rnd(100 / (100 * 9 / 24))


def test_insufficient_hub_is_not_ranked_and_not_baseline(cfg, window):
    """A hub with no snow data must not appear as 'least winter' (Rob's LA), nor set the baseline."""
    src = full_source(cfg, MEANS, kind="winter")
    src.data[("los_angeles", "winter", "winter")] = {y: None for y in range(2016, 2026)}
    src.data[("denver", "winter", "winter")] = {y: (None if y < 2021 else 99) for y in range(2016, 2026)}  # 5/10 valid
    r = A.rank(src, cfg, q(cfg, window, hazards=["winter"], period={"kind": "winter"}))
    ranked = [x["hub"] for x in r["rows"]]
    assert "los_angeles" not in ranked
    nr = next(x for x in r["not_ranked"] if x["hub"] == "los_angeles")
    assert nr["insufficient"][0]["n_valid"] == 0
    # Denver: exactly 50 % valid -> ranked, and its mean uses only valid winters
    assert r["rows"][0]["hub"] == "denver" and r["rows"][0]["hazards"]["winter"]["n_valid"] == 5
    src.data[("denver", "winter", "winter")][2021] = None   # 4/10 -> below threshold
    r = A.rank(src, cfg, q(cfg, window, hazards=["winter"], period={"kind": "winter"}))
    assert "denver" not in [x["hub"] for x in r["rows"]]
    assert r["baselines"]["winter"]["name"] == "Minneapolis"


def test_explain_contributions_sum_to_score_and_rank_without(cfg, window):
    src = full_source(cfg, MEANS)
    e = A.explain(src, cfg, q(cfg, window, view="explain", hub="dallas"))
    assert e["ranked"] and e["top_driver"]["hazard"] == "heat"
    assert abs(sum(d["contribution"] for d in e["drivers"]) - e["score"]) < 0.3
    assert e["rank_without"]["heat"]["rank_of_all"] > e["rank_of_all"]


def test_hub_detail_single_period(cfg, window):
    src = FakeSource({("denver", "snow_days", "year"): {2025: 12}})
    d = A.hub_detail(src, cfg, q(cfg, window, view="hub_detail", hub="denver", metric="snow_days",
                                 period={"kind": "year", "start": 2025}))
    assert d["value"] == 12 and d["days"] and d["unit"] == "snow days"
