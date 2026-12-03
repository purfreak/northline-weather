"""Load and validate the versioned config files (hubs + methodology). Pure: no network, no DB."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"

HAZARDS = ("winter", "hurricane", "flood", "heat")
SECONDARY_METRICS = ("snow_days", "heavy_rain_days")   # stored and shown, never scored
METRICS = HAZARDS + SECONDARY_METRICS

STATE_FIPS = {"IL": "17", "MN": "27", "MO": "29", "OH": "39", "CO": "08", "TX": "48",
              "FL": "12", "TN": "47", "CA": "06", "WA": "53", "GA": "13"}


@dataclass(frozen=True)
class Station:
    id: str
    name: str


@dataclass(frozen=True)
class Zone:
    zone: int
    start: int
    end: int | None  # inclusive; None = still in use

    def active(self, year: int) -> bool:
        return self.start <= year and (self.end is None or year <= self.end)


@dataclass(frozen=True)
class Hub:
    id: str
    name: str
    state: str
    lat: float
    lon: float
    county_fips: str
    county_name: str
    stations: tuple[Station, ...]
    zones: tuple[Zone, ...]

    @property
    def state_fips(self) -> str:
        return STATE_FIPS[self.state]

    def zone_label(self, zone: int) -> str:
        return f"{self.state}-Z{zone:03d}"


@dataclass(frozen=True)
class Config:
    hubs: tuple[Hub, ...]
    regions: dict[str, tuple[str, ...]]
    methodology: dict
    methodology_text: str
    hubs_text: str
    hubs_by_id: dict[str, Hub] = field(default_factory=dict)

    @property
    def version(self) -> str:
        return str(self.methodology["version"])

    @property
    def fingerprint(self) -> str:
        """Hash of both config files: part of the snapshot id, so a config change = a new snapshot."""
        return hashlib.sha256((self.methodology_text + self.hubs_text).encode()).hexdigest()[:8]

    def hazard(self, h: str) -> dict:
        return self.methodology["hazards"][h]


def load_config(config_dir: Path = CONFIG_DIR) -> Config:
    hubs_text = (config_dir / "hubs.yaml").read_text()
    meth_text = (config_dir / "methodology.yaml").read_text()
    raw = yaml.safe_load(hubs_text)
    meth = yaml.safe_load(meth_text)
    hubs = []
    for h in raw["hubs"]:
        hubs.append(Hub(
            id=h["id"], name=h["name"], state=h["state"], lat=float(h["lat"]), lon=float(h["lon"]),
            county_fips=str(h["county"]["fips"]), county_name=h["county"]["name"],
            stations=tuple(Station(s["id"], s["name"]) for s in h["stations"]),
            zones=tuple(Zone(int(z["zone"]), int(z["from"]), z.get("to")) for z in h["zones"]),
        ))
    ids = [h.id for h in hubs]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate hub id in hubs.yaml")
    regions = {k: tuple(v) for k, v in raw.get("regions", {}).items()}
    for r, members in regions.items():
        unknown = set(members) - set(ids)
        if unknown:
            raise ValueError(f"region {r} has unknown hubs {unknown}")
    if set(meth["hazards"]) != set(HAZARDS):
        raise ValueError("methodology.yaml must define exactly the hazards " + ", ".join(HAZARDS))
    return Config(hubs=tuple(hubs), regions=regions, methodology=meth, methodology_text=meth_text,
                  hubs_text=hubs_text, hubs_by_id={h.id: h for h in hubs})


@lru_cache(maxsize=1)
def get_config() -> Config:
    return load_config()
