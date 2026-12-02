"""Read-only access to the snapshot. The connection is opened with mode=ro, so nothing in the
question-answering path can write to the data, whatever a tool or a model asks for."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

from core.config import ROOT

DEFAULT_DB = ROOT / "data" / "northline.sqlite"


@dataclass(frozen=True)
class PeriodRow:
    start_year: int
    value: int | None
    sufficient: bool
    coverage: float | None
    station_id: str | None
    reason: str | None
    basis: str = "observed"


class Store:
    """Metric source over a snapshot file. Period metrics are small and cached in memory."""

    def __init__(self, path: Path = DEFAULT_DB):
        self.path = Path(path)
        if not self.path.exists():
            raise FileNotFoundError(f"snapshot not found: {self.path} (run: python -m ingest build)")
        self._db = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True, check_same_thread=False)

    def _q(self, sql: str, args: tuple = ()) -> list[tuple]:
        return self._db.execute(sql, args).fetchall()

    @cached_property
    def meta(self) -> dict:
        return {k: json.loads(v) for k, v in self._q("SELECT key, value FROM meta")}

    @property
    def snapshot_id(self) -> str:
        return self.meta["snapshot_id"]

    @property
    def window(self) -> dict:
        return self.meta["default_window"]

    @cached_property
    def _metrics(self) -> dict[tuple[str, str, str], list[PeriodRow]]:
        out: dict[tuple[str, str, str], list[PeriodRow]] = {}
        # snapshots built before methodology 1.1.0 have no basis column (everything was observed)
        cols = {r[1] for r in self._q("PRAGMA table_info(period_metrics)")}
        basis = "coalesce(basis, 'observed')" if "basis" in cols else "'observed'"
        for hub, metric, kind, y, v, s, c, st, r, b in self._q(
                "SELECT hub_id, metric, kind, start_year, value, sufficient, coverage, station_id, reason, "
                f"{basis} FROM period_metrics ORDER BY hub_id, metric, kind, start_year"):
            out.setdefault((hub, metric, kind), []).append(PeriodRow(y, v, bool(s), c, st, r, b))
        return out

    def periods(self, hub_id: str, metric: str, kind: str, start: int, end: int) -> list[PeriodRow]:
        return [r for r in self._metrics.get((hub_id, metric, kind), []) if start <= r.start_year <= end]

    def evidence(self, hub_id: str, metric: str, period_key: str) -> list[dict]:
        row = self._q("SELECT evidence FROM period_metrics WHERE hub_id=? AND metric=? AND period=?",
                      (hub_id, metric, period_key))
        return json.loads(row[0][0]) if row else []

    def stations(self, hub_id: str) -> list[dict]:
        return [{"id": i, "rank": r, "name": n, "last_obs": lo} for i, r, n, lo in
                self._q("SELECT id, rank, name, last_obs FROM stations WHERE hub_id=? ORDER BY rank", (hub_id,))]

    def hub_row(self, hub_id: str) -> dict:
        r = self._q("SELECT id, name, state, county_fips, county_name, zones, region FROM hubs WHERE id=?", (hub_id,))[0]
        return {"id": r[0], "name": r[1], "state": r[2], "county": {"fips": r[3], "name": r[4]},
                "zones": json.loads(r[5]), "region": r[6]}

    def damage_events(self, hub_ids: tuple[str, ...], first: str, last: str) -> list[tuple]:
        marks = ",".join("?" * len(hub_ids))
        return self._q(f"SELECT hub_id, event_type, damage_property, date FROM storm_events "
                       f"WHERE hub_id IN ({marks}) AND date BETWEEN ? AND ?", (*hub_ids, first, last))

    def changes(self) -> list[dict]:
        cols = ("snapshot_id", "previous_snapshot_id", "kind", "hub_id", "metric", "detail", "payload")
        return [dict(zip(cols, r)) | {"payload": json.loads(r[6]) if r[6] else None}
                for r in self._q(f"SELECT {', '.join(cols)} FROM changes ORDER BY rowid")]
