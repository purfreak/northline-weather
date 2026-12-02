"""Shared fixtures. No network, no API key: everything here is synthetic or the committed snapshot."""
from __future__ import annotations

import datetime as dt

import pytest

from core.config import Hub, Station, Zone, get_config
from core.store import PeriodRow


@pytest.fixture(scope="session")
def cfg():
    return get_config()


class FakeSource:
    """In-memory metric source: {(hub, metric, kind): {year: value or None (= insufficient)}}."""

    def __init__(self, data: dict, stations: dict | None = None):
        self.data = data
        self._stations = stations or {}

    def periods(self, hub_id, metric, kind, start, end):
        rows = []
        for y, v in sorted(self.data.get((hub_id, metric, kind), {}).items()):
            if start <= y <= end:
                rows.append(PeriodRow(y, v, v is not None, 1.0 if v is not None else 0.2, "ST1",
                                      None if v is not None else "insufficient snowfall data"))
        return rows

    def evidence(self, hub_id, metric, period_key):
        return [{"date": "2025-01-01", "snow_in": 1.0, "station": "ST1"}]

    def damage_events(self, hub_ids, first, last):
        return []

    def stations(self, hub_id):
        return self._stations.get(hub_id, [{"id": "ST1", "rank": 0, "name": "Airport", "last_obs": None}])


def full_source(cfg, means: dict[str, dict[str, float]], years=range(2016, 2026), kind="year") -> FakeSource:
    """Every hub gets a constant value per period for each hazard (missing hazard -> 0)."""
    data = {}
    for h in cfg.hubs:
        for hz in ("winter", "hurricane", "flood", "heat", "snow_days"):
            v = means.get(h.id, {}).get(hz, 0)
            data[(h.id, hz, kind)] = {y: v for y in years}
    return FakeSource(data)


@pytest.fixture
def window():
    return {"years": [2016, 2025], "winters": [2016, 2025]}


def make_hub(stations=("PRIMARY", "FALLBACK")) -> Hub:
    return Hub(id="testhub", name="Testhub", state="CA", lat=34.0, lon=-118.0, county_fips="06037",
               county_name="Test", stations=tuple(Station(s, s.title()) for s in stations),
               zones=(Zone(41, 1996, None),))


def daily(start: dt.date, end: dt.date, **values) -> dict[dt.date, dict[str, int]]:
    """Daily obs with constant element values, e.g. daily(a, b, snow=0, tmax=200)."""
    out = {}
    d = start
    while d <= end:
        out[d] = dict(values)
        d += dt.timedelta(days=1)
    return out
