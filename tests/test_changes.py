"""Change tracking (D12) on the committed snapshot, which was built on top of a 2025-06-30 snapshot."""
import shutil

from core.store import Store
from ingest.diff import finalize


def test_committed_snapshot_records_the_refresh_diff():
    ch = Store().changes()
    kinds = {c["kind"] for c in ch}
    assert {"window", "rank_move", "new_events", "coverage"} <= kinds
    assert any(c["kind"] == "refresh" and "simulated" in c["detail"] for c in ch)
    first = [c for c in ch if c["previous_snapshot_id"].startswith("20250630-")]   # the simulated refresh (D23)
    assert first and ch[:len(first)] == first                                      # oldest history first
    window = next(c for c in ch if c["kind"] == "window")
    assert window in first and window["payload"] == {"old": {"years": [1996, 2024], "winters": [1996, 2024]},
                                 "new": {"years": [1996, 2025], "winters": [1996, 2025]}}
    # Miami's winter coverage crosses the 50 % threshold when winter 2025-26 is added (see DECISIONS D3)
    assert any(c["kind"] == "coverage" and c["hub_id"] == "miami" and "now ranked" in c["detail"] for c in first)


def test_methodology_refresh_names_the_zero_snow_rule():
    ch = Store().changes()
    refresh = [c for c in ch if c["kind"] == "methodology" and "to 1.1.0" in c["detail"]]
    assert refresh, "the 1.1.0 refresh is kept in the history"
    same = [c for c in ch if c["snapshot_id"] == refresh[0]["snapshot_id"]]
    assert any(c["hub_id"] == "miami" and "treated as zero" in c["detail"] for c in same)


def test_new_reporting_change_flag_is_listed_in_what_changed():
    s = Store()
    latest = [c for c in s.changes() if c["snapshot_id"] == s.snapshot_id]
    flag = [c for c in latest if c["kind"] == "reporting_change"]
    assert [(c["hub_id"], c["metric"]) for c in flag] == [("miami", "flood")]
    assert "from 2015" in flag[0]["detail"] and flag[0]["payload"]["step_year"] == 2015


def test_new_events_include_the_partial_current_year():
    ch = Store().changes()
    chicago_flood = next(c for c in ch if c["kind"] == "new_events" and c["hub_id"] == "chicago" and c["metric"] == "flood")
    assert chicago_flood["payload"]["last"] >= "2026-01-01"
    assert chicago_flood["payload"]["since"] == "2025-06-30"


def test_coverage_noise_is_not_reported():
    """The window growing by one year is not a coverage change; only missing-period changes are."""
    ch = Store().changes()
    assert not any("now has data for" in c["detail"] for c in ch)


def test_history_is_kept_when_rebuilding_the_same_snapshot(tmp_path):
    out, tmp = tmp_path / "northline.sqlite", tmp_path / "northline.sqlite.tmp"
    shutil.copy(Store().path, out)
    shutil.copy(Store().path, tmp)
    n_before = len(Store(out).changes())
    import sqlite3
    db = sqlite3.connect(tmp)
    db.execute("DELETE FROM changes")   # a fresh build has an empty changes table
    db.commit()
    db.close()
    finalize(tmp, out, Store(out).meta | {"zone_gap_warnings": []})
    assert len(Store(out).changes()) == n_before
