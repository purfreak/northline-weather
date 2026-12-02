"""Hurricane-track geometry, including the dateline bug found during exploration (Hector 2018 'near Miami')."""
import datetime as dt

from core.geo import Fix, closest_approach

MIAMI = (25.76, -80.19)
TROP = {"TD", "TS", "HU", "SD", "SS"}
T0 = dt.datetime(2020, 8, 1)


def fix(h, status, lat, lon, kt):
    return Fix(T0 + dt.timedelta(hours=h), status, lat, lon, kt)


def test_dateline_crossing_is_not_near_miami():
    # A Pacific storm at ~25N crossing 180 degrees. Projected naively, this segment sweeps across the
    # whole globe at Miami's latitude.
    track = [fix(0, "HU", 25.5, 179.8, 100), fix(6, "HU", 25.9, -179.6, 100)]
    assert closest_approach(*MIAMI, track, tropical=TROP, min_wind_kt=34) is None


def test_distance_is_to_the_segment_not_just_the_fixes():
    # Fixes ~300 km either side of Miami; the segment passes straight over it.
    track = [fix(0, "HU", 25.76, -83.2, 90), fix(6, "HU", 25.76, -77.2, 90)]
    a = closest_approach(*MIAMI, track, tropical=TROP, min_wind_kt=34)
    assert a is not None and a.distance_mi < 1
    assert abs(a.time - (T0 + dt.timedelta(hours=3))) < dt.timedelta(minutes=1)  # midpoint of the segment


def test_extratropical_and_weak_segments_do_not_count():
    ex = [fix(0, "EX", 25.76, -83.2, 60), fix(6, "EX", 25.76, -77.2, 60)]
    assert closest_approach(*MIAMI, ex, tropical=TROP, min_wind_kt=34) is None
    weak = [fix(0, "TD", 25.76, -83.2, 25), fix(6, "TD", 25.76, -77.2, 30)]
    assert closest_approach(*MIAMI, weak, tropical=TROP, min_wind_kt=34) is None


def test_wind_is_interpolated_at_closest_point():
    track = [fix(0, "TS", 25.76, -83.2, 60), fix(6, "TS", 25.76, -77.2, 40)]
    a = closest_approach(*MIAMI, track, tropical=TROP, min_wind_kt=34)
    assert a is not None and abs(a.wind_kt - 50) < 0.5
