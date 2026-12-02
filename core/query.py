"""The canonical query: one normalized form shared by LLM tools, API endpoints and committee links.

Two requests that mean the same thing canonicalize to the same Query (same JSON, same link), which is what
makes "ask again in front of the committee" give the identical list (Priya), whatever words were used.
"""
from __future__ import annotations

import base64
import json
from dataclasses import asdict, dataclass, field

from core.config import HAZARDS, METRICS, Config

VIEWS = ("ranking", "explain", "hub_detail", "damage")
PERIOD_KINDS = ("year", "winter")


class QueryError(ValueError):
    """Invalid query; the message is safe to show to the user."""


@dataclass(frozen=True)
class PeriodRange:
    kind: str     # "year" | "winter"
    start: int    # first period (winter identified by its start year)
    end: int      # last period, inclusive

    def label(self) -> str:
        if self.kind == "year":
            return str(self.start) if self.start == self.end else f"{self.start}–{self.end}"
        w = lambda y: f"{y}–{(y + 1) % 100:02d}"
        return f"winter {w(self.start)}" if self.start == self.end else f"winters {w(self.start)} to {w(self.end)}"

    @property
    def n_periods(self) -> int:
        return self.end - self.start + 1


@dataclass(frozen=True)
class Query:
    view: str
    hazards: tuple[str, ...] = ()
    weights: tuple[tuple[str, float], ...] = ()
    hubs: tuple[str, ...] = ()
    region: str | None = None
    period: PeriodRange | None = None
    hub: str | None = None
    metric: str | None = None
    extra: dict = field(default_factory=dict, compare=False, hash=False)

    @property
    def weight_map(self) -> dict[str, float]:
        return dict(self.weights)

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("extra")
        d["weights"] = dict(self.weights)
        d["hazards"], d["hubs"] = list(self.hazards), list(self.hubs)
        return {k: v for k, v in d.items() if v not in (None, [], {})}

    def encode(self) -> str:
        """Compact, URL-safe encoding for committee links."""
        raw = json.dumps(self.to_dict(), separators=(",", ":"), sort_keys=True).encode()
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode(token: str) -> dict:
    try:
        pad = "=" * (-len(token) % 4)
        return json.loads(base64.urlsafe_b64decode(token + pad))
    except Exception as e:  # noqa: BLE001
        raise QueryError("this link is not a valid query") from e


def canonicalize(raw: dict, cfg: Config, window: dict) -> Query:
    """Validate and normalize. `window` = snapshot default window {"years": [a, b], "winters": [a, b]}."""
    view = raw.get("view") or "ranking"
    if view not in VIEWS:
        raise QueryError(f"unknown view '{view}'")
    hub_ids = [h.id for h in cfg.hubs]

    # hazards: known only, canonical order, default all
    hz = raw.get("hazards") or []
    if isinstance(hz, str):
        hz = [hz]
    bad = [h for h in hz if h not in HAZARDS]
    if bad:
        raise QueryError(f"unknown hazard(s): {', '.join(map(str, bad))}. Known: {', '.join(HAZARDS)}")
    hazards = tuple(h for h in HAZARDS if h in hz) or HAZARDS

    # weights: only for selected hazards; default from methodology; 0 < w <= max
    defaults = cfg.methodology["scoring"]["default_weights"]
    max_w = float(cfg.methodology["scoring"]["max_weight"])
    wraw = raw.get("weights") or {}
    if not isinstance(wraw, dict):
        raise QueryError("weights must be a mapping of hazard to number")
    weights = []
    for h in hazards:
        w = wraw.get(h, defaults[h])
        try:
            w = float(w)
        except (TypeError, ValueError):
            raise QueryError(f"weight for {h} must be a number") from None
        if not 0 < w <= max_w:
            raise QueryError(f"weight for {h} must be above 0 and at most {max_w:g} (to drop a hazard, leave it out)")
        weights.append((h, round(w, 2)))

    # hubs: region expands; config order; default all
    region = raw.get("region")
    hubs_in = raw.get("hubs") or []
    if isinstance(hubs_in, str):
        hubs_in = [hubs_in]
    if region:
        region = str(region).lower()
        if region not in cfg.regions:
            raise QueryError(f"unknown region '{region}'. Known: {', '.join(cfg.regions)}")
        hubs_in = list(hubs_in) + list(cfg.regions[region])
    bad = [h for h in hubs_in if h not in hub_ids]
    if bad:
        raise QueryError(f"not a Northline hub: {', '.join(map(str, bad))}")
    hubs = tuple(h for h in hub_ids if h in hubs_in) or tuple(hub_ids)
    region = next((r for r, m in cfg.regions.items() if tuple(h for h in hub_ids if h in m) == hubs), None)
    if hubs == tuple(hub_ids):
        region = None

    # period
    p = raw.get("period") or {}
    # default unit: winter seasons for a winter-only question (D24), else calendar years
    winter_only = view in ("ranking", "damage") and hazards == ("winter",)
    kind = p.get("kind") or ("winter" if raw.get("winter") or winter_only else "year")
    if kind not in PERIOD_KINDS:
        raise QueryError("period kind must be 'year' or 'winter'")
    lo, hi = window["years"] if kind == "year" else window["winters"]
    first = int(cfg.methodology["window"]["first_year"])
    try:
        start = int(p.get("start", lo))
        end = int(p.get("end", start if "start" in p else hi))
    except (TypeError, ValueError):
        raise QueryError("period start/end must be years") from None
    if start > end:
        start, end = end, start
    if start < first:
        raise QueryError(f"history starts in {first}")
    if end > hi + 1:
        raise QueryError(f"data is only complete through {'winter ' + str(hi) + '–' + str((hi + 1) % 100).zfill(2) if kind == 'winter' else hi}")
    period = PeriodRange(kind, start, end)

    hub = raw.get("hub")
    metric = raw.get("metric")
    if view in ("explain", "hub_detail"):
        if hub not in hub_ids:
            raise QueryError(f"not a Northline hub: {hub}")
    else:
        hub = None
    if view == "hub_detail":
        metric = metric or (hazards[0] if len(hazards) == 1 else None)
        if metric not in METRICS:
            raise QueryError(f"metric must be one of {', '.join(METRICS)}")
        return Query(view, (), (), (), None, period, hub, metric)
    if view == "explain":
        return Query(view, hazards, tuple(weights), (), None, period, hub, None)
    if view == "damage":
        return Query(view, hazards, (), hubs, region, period, None, None)
    return Query(view, hazards, tuple(weights), hubs, region, period, None, None)


def describe_changes(old: Query | None, new: Query, cfg: Config) -> list[str]:
    """Human-readable differences, shown in the UI ("ok, and without heat?" -> "Removed: Heat")."""
    if old is None:
        return []
    lab = lambda h: cfg.hazard(h)["label"]
    out = []
    if old.view != new.view:
        out.append(f"View: {old.view.replace('_', ' ')} → {new.view.replace('_', ' ')}")
    removed = [h for h in old.hazards if h not in new.hazards]
    added = [h for h in new.hazards if h not in old.hazards]
    if old.hazards and new.hazards:
        out += [f"Removed: {lab(h)}" for h in removed] + [f"Added: {lab(h)}" for h in added]
    ow, nw = old.weight_map, new.weight_map
    for h in new.hazards:
        if h in ow and ow[h] != nw.get(h):
            out.append(f"Weight: {lab(h)} ×{ow[h]:g} → ×{nw[h]:g}")
    if old.hubs and new.hubs and old.hubs != new.hubs:
        name = lambda q: q.region.title() if q.region else (f"{len(q.hubs)} hubs" if len(q.hubs) != len(cfg.hubs) else "all hubs")
        out.append(f"Hubs: {name(old)} → {name(new)}")
    if old.period and new.period and old.period != new.period:
        out.append(f"Period: {old.period.label()} → {new.period.label()}")
    if old.hub != new.hub and new.hub:
        out.append(f"Hub: {cfg.hubs_by_id[new.hub].name}")
    return out
