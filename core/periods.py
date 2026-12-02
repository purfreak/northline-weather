"""Periods: calendar years and winter seasons (Nov-Mar, spanning two calendar years).

A winter is identified by its START year: winter 2024 = "winter 2024-25" = 1 Nov 2024 .. 31 Mar 2025.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Iterator, Literal

Kind = Literal["year", "winter"]
WINTER_MONTHS = (11, 12, 1, 2, 3)


@dataclass(frozen=True, order=True)
class Period:
    kind: Kind
    start_year: int

    @property
    def first_day(self) -> dt.date:
        return dt.date(self.start_year, 1, 1) if self.kind == "year" else dt.date(self.start_year, 11, 1)

    @property
    def last_day(self) -> dt.date:
        return dt.date(self.start_year, 12, 31) if self.kind == "year" else dt.date(self.start_year + 1, 3, 31)

    @property
    def n_days(self) -> int:
        return (self.last_day - self.first_day).days + 1

    @property
    def label(self) -> str:
        if self.kind == "year":
            return str(self.start_year)
        return f"winter {self.start_year}-{(self.start_year + 1) % 100:02d}"

    @property
    def key(self) -> str:  # stable string id used in DB and API
        return f"{self.kind}:{self.start_year}"

    def contains(self, d: dt.date) -> bool:
        return self.first_day <= d <= self.last_day

    def days(self) -> Iterator[dt.date]:
        d = self.first_day
        while d <= self.last_day:
            yield d
            d += dt.timedelta(days=1)

    @staticmethod
    def from_key(key: str) -> "Period":
        kind, y = key.split(":")
        if kind not in ("year", "winter"):
            raise ValueError(f"bad period kind {kind}")
        return Period(kind, int(y))  # type: ignore[arg-type]


def winter_of(d: dt.date) -> int | None:
    """Start year of the winter season containing date d, or None if d is Apr-Oct."""
    if d.month >= 11:
        return d.year
    if d.month <= 3:
        return d.year - 1
    return None


def periods_of(d: dt.date) -> list[Period]:
    """All periods (year and, if applicable, winter) that contain date d."""
    out = [Period("year", d.year)]
    w = winter_of(d)
    if w is not None:
        out.append(Period("winter", w))
    return out


def last_complete(kind: Kind, covered_through: dt.date) -> int:
    """Latest period of this kind that ends on or before covered_through."""
    if kind == "year":
        return covered_through.year if covered_through >= dt.date(covered_through.year, 12, 31) else covered_through.year - 1
    # winter W ends 31 Mar W+1
    y = covered_through.year - 1  # winter starting the previous year ends 31 Mar this year
    return y if covered_through >= dt.date(y + 1, 3, 31) else y - 1
