"""Hurricane-track geometry: closest approach of a best track to a hub. Pure functions.

Tracks are 6-hourly fixes ~100+ km apart, so distance is measured to each track *segment*, not just
to the fixes. Wind is interpolated linearly along the segment. Segments that jump more than 180 degrees
of longitude cross the dateline and are skipped (they are nowhere near a US hub, but a naive projection
draws them across the globe; see tests).
"""
from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass

KM_PER_MILE = 1.609344


@dataclass(frozen=True)
class Fix:
    time: dt.datetime
    status: str      # HURDAT2 status: TD, TS, HU, EX, SD, SS, LO, WV, DB
    lat: float
    lon: float       # degrees east (west is negative)
    wind_kt: int


@dataclass(frozen=True)
class Approach:
    distance_mi: float
    wind_kt: float
    time: dt.datetime


def _project(lat0: float, lon0: float, lat: float, lon: float) -> tuple[float, float]:
    """Local equirectangular projection (km) around (lat0, lon0). Accurate to well under 1 % at < 500 km."""
    return ((lon - lon0) * 111.32 * math.cos(math.radians(lat0)), (lat - lat0) * 110.57)


def closest_approach(lat0: float, lon0: float, fixes: list[Fix], *, tropical: set[str],
                     min_wind_kt: float) -> Approach | None:
    """Closest point of the track to (lat0, lon0) among segments where the storm is tropical/subtropical
    (status at either end in `tropical`) and the interpolated wind at that point is >= min_wind_kt."""
    if not fixes:
        return None
    segments = list(zip(fixes, fixes[1:])) or [(fixes[0], fixes[0])]
    best: Approach | None = None
    for a, b in segments:
        if abs(a.lon - b.lon) > 180:
            continue  # dateline crossing
        if a.status not in tropical and b.status not in tropical:
            continue
        ax, ay = _project(lat0, lon0, a.lat, a.lon)
        bx, by = _project(lat0, lon0, b.lat, b.lon)
        dx, dy = bx - ax, by - ay
        seg2 = dx * dx + dy * dy
        t = 0.0 if seg2 == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / seg2))
        wind = a.wind_kt + t * (b.wind_kt - a.wind_kt)
        if wind < min_wind_kt:
            # closest point too weak; check the stronger endpoint so a storm that weakens on approach
            # still counts where it was strong enough
            cand = [(0.0, a.wind_kt), (1.0, b.wind_kt)]
            cand = [(tt, w) for tt, w in cand if w >= min_wind_kt and (a if tt == 0 else b).status in tropical]
            if not cand:
                continue
            t, wind = min(cand, key=lambda c: math.hypot(ax + c[0] * dx, ay + c[0] * dy))
        dist_km = math.hypot(ax + t * dx, ay + t * dy)
        when = a.time + (b.time - a.time) * t
        if best is None or dist_km / KM_PER_MILE < best.distance_mi:
            best = Approach(round(dist_km / KM_PER_MILE, 1), round(wind, 1), when)
    return best
