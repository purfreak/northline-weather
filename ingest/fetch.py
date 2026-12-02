"""Downloading. The ONLY network code in the project; never called while answering questions.

Every download goes to a temp file, is validated, and only then renamed into the cache, so a dropped
connection never leaves a truncated file that looks complete (seen during exploration with NCEI).
"""
from __future__ import annotations

import gzip
import logging
import re
import time
from pathlib import Path

import httpx

log = logging.getLogger("ingest")

NCEI_GHCN = "https://www.ncei.noaa.gov/data/global-historical-climatology-network-daily/access/{id}.csv"
AWS_GHCN = "https://noaa-ghcn-pds.s3.amazonaws.com/csv/by_station/{id}.csv"   # frozen at 2025-02-09 (see D1)
STORM_EVENTS_DIR = "https://www.ncei.noaa.gov/pub/data/swdi/stormevents/csvfiles/"
HURDAT_DIR = "https://www.nhc.noaa.gov/data/hurdat/"
# Pinned by exact name: the directory mixes MMDDYY and MMDDYYYY suffixes, so "latest by name" is wrong.
HURDAT_FILES = {"atlantic": "hurdat2-1851-2025-092326.txt", "east_pacific": "hurdat2-nepac-1949-2025-092926.txt"}

UA = {"User-Agent": "northline-weather-ingest/0.1"}


def _download(url: str, dest: Path, validate, *, attempts: int = 3, timeout: float = 300) -> None:
    tmp = dest.with_suffix(dest.suffix + ".part")
    dest.parent.mkdir(parents=True, exist_ok=True)
    last: Exception | None = None
    for i in range(attempts):
        try:
            with httpx.stream("GET", url, headers=UA, timeout=timeout, follow_redirects=True) as r:
                r.raise_for_status()
                with open(tmp, "wb") as fh:
                    for chunk in r.iter_bytes(1 << 16):
                        fh.write(chunk)
            validate(tmp)
            tmp.replace(dest)
            return
        except Exception as e:  # noqa: BLE001 - retry anything, report the last
            last = e
            log.warning("download failed (%s/%s) %s: %s", i + 1, attempts, url, e)
            time.sleep(2 * (i + 1))
    tmp.unlink(missing_ok=True)
    raise RuntimeError(f"could not download {url}: {last}")


def _csv_header_check(prefix: bytes):
    def check(p: Path) -> None:
        with open(p, "rb") as fh:
            head = fh.read(len(prefix))
        if head != prefix:
            raise ValueError(f"unexpected header {head[:40]!r}")
    return check


def _gzip_check(p: Path) -> None:
    with gzip.open(p, "rb") as fh:
        while fh.read(1 << 20):
            pass  # raises EOFError on a truncated file


def _text_check(p: Path) -> None:
    if p.stat().st_size < 10_000:
        raise ValueError("file too small")


def fetch_ghcn(station_id: str, raw: Path, offline: bool) -> tuple[Path, str]:
    """Returns (path, format) where format is 'ncei' (wide) or 'aws' (long)."""
    ncei = raw / "ghcn" / f"{station_id}.ncei.csv"
    aws = raw / "ghcn" / f"{station_id}.aws.csv"
    if offline:
        for p, f in ((ncei, "ncei"), (aws, "aws")):
            if p.exists():
                return p, f
        raise FileNotFoundError(f"--offline but no cached GHCN file for {station_id}")
    try:
        _download(NCEI_GHCN.format(id=station_id), ncei, _csv_header_check(b'"STATION","DATE"'))
        return ncei, "ncei"
    except RuntimeError:
        log.error("NCEI unavailable for %s; falling back to the AWS mirror (may be stale; data-as-of will show it)", station_id)
        _download(AWS_GHCN.format(id=station_id), aws, _csv_header_check(b"ID,DATE,ELEMENT"))
        return aws, "aws"


def list_storm_event_files(raw: Path, offline: bool, first_year: int) -> dict[int, Path]:
    """Latest-compiled 'details' file per year. Downloads missing ones unless offline."""
    se_dir = raw / "stormevents"
    se_dir.mkdir(parents=True, exist_ok=True)
    pat = re.compile(r"StormEvents_details-ftp_v1\.0_d(\d{4})_c(\d{8})\.csv\.gz")
    names: dict[int, str] = {}
    if not offline:
        listing = httpx.get(STORM_EVENTS_DIR, headers=UA, timeout=120, follow_redirects=True).text
        found = sorted(set(m.group(0) for m in pat.finditer(listing)))
    else:
        found = sorted(p.name for p in se_dir.glob("*.csv.gz"))
    for n in found:
        m = pat.fullmatch(n)
        if m and int(m.group(1)) >= first_year:
            y = int(m.group(1))
            if y not in names or m.group(2) > pat.fullmatch(names[y]).group(2):
                names[y] = n
    out = {}
    for y, n in sorted(names.items()):
        p = se_dir / n
        if not p.exists():
            if offline:
                raise FileNotFoundError(f"--offline but {n} not cached")
            log.info("downloading %s", n)
            _download(STORM_EVENTS_DIR + n, p, _gzip_check)
        out[y] = p
    return out


def fetch_hurdat(raw: Path, offline: bool) -> dict[str, Path]:
    out = {}
    for basin, name in HURDAT_FILES.items():
        p = raw / "hurdat" / name
        if not p.exists():
            if offline:
                raise FileNotFoundError(f"--offline but {name} not cached")
            _download(HURDAT_DIR + name, p, _text_check)
        out[basin] = p
    return out
