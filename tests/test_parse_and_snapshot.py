"""Parsers on tiny inputs, and golden checks on the committed snapshot (regression tests: if a code or
config change moves these, the test says so before a user does)."""
import datetime as dt
import json

import pytest

from core import analysis as A
from core.query import canonicalize
from core.store import Store
from ingest.parse import parse_damage, parse_ghcn, parse_hurdat


@pytest.mark.parametrize("raw,val", [("10.00K", 10_000.0), ("1.5M", 1_500_000.0), ("2B", 2e9), ("0", 0.0),
                                     ("0.00K", 0.0), ("", None), ("K", None), ("abc", None)])
def test_damage_strings(raw, val):
    assert parse_damage(raw) == val


def test_ghcn_quality_flagged_values_are_missing(tmp_path):
    p = tmp_path / "s.csv"
    p.write_text('"STATION","DATE","SNOW","SNOW_ATTRIBUTES","TMAX","TMAX_ATTRIBUTES"\n'
                 '"X","2025-01-01","   25",",,7,","  100",",,7"\n'
                 '"X","2025-01-02","   30",",X,7,","",""\n')
    obs, last = parse_ghcn(p, "ncei", dt.date(2025, 1, 1), dt.date(2025, 12, 31))
    assert obs[dt.date(2025, 1, 1)] == {"snow": 25, "tmax": 100}
    assert dt.date(2025, 1, 2) not in obs     # failed QC (flag X) -> missing, not a value
    assert last == dt.date(2025, 1, 1)


def test_hurdat_parse(tmp_path):
    p = tmp_path / "h.txt"
    p.write_text("AL092008,                IKE,     2,\n"
                 "20080913, 0000,  , HU, 29.1N,  94.6W,  95,  954,\n"
                 "20080913, 0700, L, HU, 29.3N,  94.7W,  95,  951,\n")
    (s,) = parse_hurdat(p)
    assert s.name == "IKE" and len(s.fixes) == 2 and s.fixes[1].lon == -94.7 and s.fixes[1].wind_kt == 95


# --- golden checks on data/northline.sqlite --------------------------------------------------------------
@pytest.fixture(scope="module")
def store():
    return Store()


def test_snapshot_window(store):
    assert store.window == {"years": [1996, 2025], "winters": [1996, 2025]}


def test_denver_2025_snow_days_matches_hand_count(store, cfg):
    """Verified by an independent awk count on the raw NCEI file during M1."""
    q = canonicalize({"view": "hub_detail", "hub": "denver", "metric": "snow_days",
                      "period": {"kind": "year", "start": 2025}}, cfg, store.window)
    d = A.hub_detail(store, cfg, q)
    assert d["value"] == 12
    assert [x["date"] for x in d["days"]][:3] == ["2025-01-07", "2025-01-09", "2025-01-18"]
    assert d["periods"][0]["station_id"] == "USW00003017"


def test_la_snow_comes_from_fallback_not_blank_airport(store):
    rows = store.periods("los_angeles", "snow_days", "year", 1998, 2025)
    assert all(r.sufficient and r.station_id == "USC00049152" for r in rows)


def test_miami_winter_valid_count(store, cfg):
    r = A.rank(store, cfg, canonicalize({"hazards": ["winter"], "period": {"kind": "winter"}}, cfg, store.window))
    miami = next(x for x in r["rows"] if x["hub"] == "miami")
    w = miami["hazards"]["winter"]
    # 15 winters observed at a station (D3); the other 15 are zero by evidence (D25), never silently
    assert w["n_valid"] - w["n_treated_as_zero"] == 15 and w["n_treated_as_zero"] == 15


def test_real_ranking_is_deterministic_and_fixed_normalized(store, cfg):
    q_all = canonicalize({"hazards": ["winter"], "period": {"kind": "winter"}}, cfg, store.window)
    q_mw = canonicalize({"hazards": ["winter"], "region": "midwest", "period": {"kind": "winter"}}, cfg, store.window)
    a, b = A.rank(store, cfg, q_all), A.rank(store, cfg, q_all)
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
    mw = A.rank(store, cfg, q_mw)
    scores = {r["hub"]: r["score"] for r in a["rows"]}
    assert [r["name"] for r in mw["rows"]] == ["Minneapolis", "Chicago", "Columbus", "Kansas City"]
    assert all(r["score"] == scores[r["hub"]] for r in mw["rows"])


def test_zero_snow_evidence_applies_to_miami_only_and_is_labeled():
    """D25 on the real snapshot: Miami qualifies (all snowfall readings zero, no winter reports); nobody else."""
    from fastapi.testclient import TestClient
    from api.main import create_app
    s = Store()
    assert set(s.meta["zero_snow_evidence"]) == {"miami"}
    ev = s.meta["zero_snow_evidence"]["miami"]
    assert ev["readings_above_zero"] == 0 and ev["winter_reports"] == 0 and ev["seasons_fully_recorded"] == 15
    c = TestClient(create_app())
    row = next(x for x in c.get("/api/rankings?hazards=winter&kind=winter").json()["result"]["rows"] if x["hub"] == "miami")
    w = row["hazards"]["winter"]
    assert (w["n_valid"], w["n_total"], w["n_treated_as_zero"]) == (30, 30, 15)
    assert w["treated_as_zero_note"].startswith("No snowfall recorded and no winter reports in 30 years; treated as zero")
    # Los Angeles never recorded snowfall either, but has winter reports: it must not qualify
    la = next(x for x in c.get("/api/rankings?hazards=winter&kind=winter").json()["result"]["rows"] if x["hub"] == "los_angeles")
    assert la["hazards"]["winter"]["n_treated_as_zero"] == 0
    assert "No snowfall recorded" in c.get("/api/methodology").json()["zero_snow_evidence"]["miami"]["note"]


def test_reporting_change_flags_on_the_real_snapshot():
    """D27 on real data: only Miami's flooding is flagged; score unchanged, flag shown wherever the figure is."""
    from fastapi.testclient import TestClient
    from api.main import create_app
    flags = Store().meta["reporting_change_flags"]
    assert [(f["hub"], f["hazard"]) for f in flags] == [("miami", "flood")]
    f = flags[0]
    assert f["step_year"] == 2015 and (f["rank_before_step"], f["n_ranked_before_step"]) == (10, 12)
    assert f["ratio"] > 3 and abs(f["control_change_pct"]) < 30 and f["known_cause"]
    c = TestClient(create_app())
    rows = {x["hub"]: x for x in c.get("/api/rankings?hazards=flood,hurricane&hubs=miami,houston").json()["result"]["rows"]}
    assert rows["miami"]["hazards"]["flood"]["reporting_change"]["tag"] == "Reporting changed in 2015; see Methodology"
    assert rows["miami"]["hazards"]["hurricane"]["reporting_change"] is None
    assert rows["houston"]["hazards"]["flood"]["reporting_change"] is None
    detail = c.get("/api/hubs/miami/detail?metric=flood").json()["result"]
    assert detail["reporting_change"] and "heavy_rain_days" in detail["periods"][0]
    assert detail["cross_checks"]["heavy_rain_days"]["in_score"] is False
    why = c.get("/api/hubs/miami").json()["result"]
    assert why["cross_checks"]["heavy_rain_days"]["mean_per_period"] is not None
    assert next(d for d in why["drivers"] if d["hazard"] == "flood")["reporting_change"]
