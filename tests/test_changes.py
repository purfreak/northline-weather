"""Change tracking (D12) on the committed snapshot, which was built on top of a 2025-06-30 snapshot."""
import shutil

from core.store import Store
from ingest.diff import finalize


def test_committed_snapshot_records_the_refresh_diff():
    ch = Store().changes()
    kinds = {c["kind"] for c in ch}
    assert {"window", "rank_move", "new_events", "coverage"} <= kinds
    assert any(c["kind"] == "refresh" and "simulated" in c["detail"] for c in ch)
    assert all(c["previous_snapshot_id"].startswith("20250630-") for c in ch)
    window = next(c for c in ch if c["kind"] == "window")
    assert window["payload"] == {"old": {"years": [1996, 2024], "winters": [1996, 2024]},
                                 "new": {"years": [1996, 2025], "winters": [1996, 2025]}}
    # Miami's winter coverage crosses the 50 % threshold when winter 2025-26 is added (see DECISIONS D3)
    assert any(c["kind"] == "coverage" and c["hub_id"] == "miami" and "now ranked" in c["detail"] for c in ch)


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
