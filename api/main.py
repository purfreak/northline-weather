"""FastAPI app. Everything the UI shows comes from these JSON endpoints (the UI is a thin client), so the
planning portal can embed the same answers later. Interactive docs at /docs.

Run: uvicorn api.main:app --reload
"""
from __future__ import annotations

import hashlib

from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from api.security import COOKIE, FailedCodes, RateLimiter, check_access, client_ip, code_matches
from api.settings import Settings, load_settings
from core import analysis as A
from core.config import HAZARDS, ROOT, get_config
from core.query import Query, QueryError, canonicalize, decode
from core.store import Store

WEB = ROOT / "web"


class Login(BaseModel):
    code: str = Field(max_length=200)


def _split(v: str | None) -> list[str]:
    return [x.strip() for x in v.split(",") if x.strip()] if v else []


def params_to_raw(view: str, hazards: str | None = None, weights: str | None = None, hubs: str | None = None,
                  region: str | None = None, kind: str | None = None, start: int | None = None,
                  end: int | None = None, **extra: Any) -> dict:
    """Query-string form -> raw query dict. weights: 'winter:2,heat:1'."""
    w = {}
    for part in _split(weights):
        k, _, val = part.partition(":")
        w[k] = val
    period = {k: v for k, v in (("kind", kind), ("start", start), ("end", end)) if v is not None}
    return {"view": view, "hazards": _split(hazards), "weights": w, "hubs": _split(hubs), "region": region,
            "period": period, **extra}


CSP = ("default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; connect-src 'self'; "
       "frame-ancestors 'none'; base-uri 'none'; form-action 'self'")


def _versioned_index(web: Path) -> str:
    html = (web / "index.html").read_text(encoding="utf-8")
    for name in ("app.js", "styles.css", "favicon.svg"):
        v = hashlib.sha256((web / name).read_bytes()).hexdigest()[:10]
        html = html.replace(f'"/static/{name}"', f'"/static/{name}?v={v}"')
    return html


def create_app(settings: Settings | None = None, store: Store | None = None, llm=None) -> FastAPI:
    settings = settings or load_settings()
    store = store or Store(settings.db_path)
    cfg = get_config()
    limiter = RateLimiter(settings.chat_per_minute, settings.chat_per_day, settings.llm_daily_budget)
    app = FastAPI(title="Northline Hub Weather Risk API", version=cfg.version,
                  description="Historical severe-weather evidence for Northline Freight hubs. "
                              "All figures are computed deterministically from a local NOAA snapshot.")
    app.state.settings, app.state.store, app.state.cfg, app.state.limiter = settings, store, cfg, limiter

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        # Set by the app itself, so they hold behind any proxy (Cloudflare tunnel in production, Caddy as alternative).
        response = await call_next(request)
        h = response.headers
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        h.setdefault("X-Frame-Options", "DENY")
        if not request.url.path.startswith(("/docs", "/redoc")):   # FastAPI's docs page loads Swagger from a CDN
            h.setdefault("Content-Security-Policy", CSP)
        if settings.cookie_secure:
            h.setdefault("Strict-Transport-Security", "max-age=31536000")
        return response

    failed_codes = FailedCodes(settings.code_attempts, settings.code_window_s, settings.code_lockout_s)
    app.state.client_ip = lambda request: client_ip(request, settings.client_ip_header)

    def guard(request: Request) -> None:
        check_access(request, settings.access_code, failed_codes, app.state.client_ip(request))

    def meta() -> dict:
        m = store.meta
        return {"snapshot_id": m["snapshot_id"], "data_as_of": m["data_as_of"],
                "methodology_version": m["methodology_version"], "default_window": m["default_window"],
                "built_at": m["built_at"], "as_of_cutoff": m["as_of_cutoff"]}

    def envelope(q: Query) -> dict:
        return {"query": q.to_dict(), "link": {"q": q.encode(), "snap": store.snapshot_id},
                "result": A.run(store, cfg, q), "meta": meta()}

    def answer(raw: dict) -> dict:
        try:
            return envelope(canonicalize(raw, cfg, store.window))
        except QueryError as e:
            raise HTTPException(400, str(e)) from None

    app.state.answer, app.state.envelope, app.state.meta = answer, envelope, meta

    # ------------------------------------------------------------------ open endpoints
    @app.get("/health")
    def health():
        return {"status": "ok", "snapshot_id": store.snapshot_id, "methodology_version": cfg.version,
                "data_as_of": store.meta["data_as_of"], "llm_configured": settings.llm_configured,
                "access_code_required": bool(settings.access_code)}

    @app.post("/api/login")
    def login(body: Login, request: Request, response: Response):
        if not settings.access_code:
            return {"ok": True}
        ip = app.state.client_ip(request)
        failed_codes.check(ip)
        code = body.code.strip()                     # pasted codes often carry spaces
        if not code_matches(code, settings.access_code):
            failed_codes.record(ip)
            raise HTTPException(401, "wrong access code")
        response.set_cookie(COOKIE, code, httponly=True, samesite="strict", secure=settings.cookie_secure,
                            max_age=30 * 86400)
        return {"ok": True}

    # ------------------------------------------------------------------ deterministic endpoints
    @app.get("/api/meta", dependencies=[Depends(guard)])
    def get_meta():
        return {**meta(), "hazards": [{"id": h, "label": cfg.hazard(h)["label"], "unit": cfg.hazard(h)["unit"]} for h in HAZARDS],
                "hubs": [{"id": h.id, "name": h.name, "state": h.state} for h in cfg.hubs],
                "regions": {r: list(m) for r, m in cfg.regions.items()}, "llm_configured": settings.llm_configured}

    @app.get("/api/methodology", dependencies=[Depends(guard)])
    def methodology():
        return {"version": cfg.version, "methodology": cfg.methodology,
                "hubs": [store.hub_row(h.id) | {"stations": store.stations(h.id)} for h in cfg.hubs],
                "sources": {
                    "stations": "NOAA GHCN-Daily, per-station files (https://www.ncei.noaa.gov/data/global-historical-climatology-network-daily/access/)",
                    "storm_events": "NOAA Storm Events Database (https://www.ncei.noaa.gov/stormevents/)",
                    "hurricanes": "NOAA NHC HURDAT2 best tracks, Atlantic and NE Pacific (https://www.nhc.noaa.gov/data/hurdat/)"},
                "zero_snow_evidence": {h: store.meta.get("zero_snow_evidence", {})[h] | {"name": cfg.hubs_by_id[h].name}
                                       for h in store.meta.get("zero_snow_evidence", {})},
                "reporting_change": {"definition": " ".join(cfg.methodology["reporting_change"]["definition"].split()),
                                     "flags": store.meta.get("reporting_change_flags", [])},
                "snapshot": meta()}

    @app.get("/api/rankings", dependencies=[Depends(guard)])
    def rankings(hazards: str | None = None, weights: str | None = None, hubs: str | None = None,
                 region: str | None = None, kind: str | None = None, start: int | None = None, end: int | None = None):
        """Ranking with per-hazard breakdown. Example: /api/rankings?hazards=winter&region=midwest&kind=winter"""
        return answer(params_to_raw("ranking", hazards, weights, hubs, region, kind, start, end))

    @app.get("/api/hubs", dependencies=[Depends(guard)])
    def hubs_list():
        return {"hubs": [store.hub_row(h.id) | {"stations": store.stations(h.id)} for h in cfg.hubs], "meta": meta()}

    @app.get("/api/hubs/{hub_id}", dependencies=[Depends(guard)])
    def hub(hub_id: str, hazards: str | None = None, weights: str | None = None, kind: str | None = None,
            start: int | None = None, end: int | None = None):
        """Why a hub ranks where it does (contributions, comparisons, rank without each hazard)."""
        if hub_id not in cfg.hubs_by_id:
            raise HTTPException(404, f"not a Northline hub: {hub_id}")
        out = answer(params_to_raw("explain", hazards, weights, None, None, kind, start, end, hub=hub_id))
        out["hub"] = store.hub_row(hub_id) | {"stations": store.stations(hub_id)}
        return out

    @app.get("/api/hubs/{hub_id}/detail", dependencies=[Depends(guard)])
    def hub_detail(hub_id: str, metric: str, kind: str | None = None, start: int | None = None, end: int | None = None):
        """Exact counts per period for one metric; for a single period, every counted day and its source."""
        return answer(params_to_raw("hub_detail", None, None, None, None, kind, start, end, hub=hub_id, metric=metric))

    @app.get("/api/damage", dependencies=[Depends(guard)])
    def damage(hazards: str | None = None, hubs: str | None = None, region: str | None = None,
               kind: str | None = None, start: int | None = None, end: int | None = None):
        """Reported property damage (all owners, nominal USD). Never part of the score."""
        return answer(params_to_raw("damage", hazards, None, hubs, region, kind, start, end))

    @app.get("/api/query", dependencies=[Depends(guard)])
    def from_link(q: str, snap: str | None = None):
        """Committee link (D18): re-render a canonical query from the deterministic core, no LLM involved."""
        try:
            out = envelope(canonicalize(decode(q), cfg, store.window))
        except QueryError as e:
            raise HTTPException(400, str(e)) from None
        out["link_status"] = {"created_with": snap, "current": store.snapshot_id,
                              "refreshed_since": bool(snap) and snap != store.snapshot_id}
        return out

    @app.get("/api/changes", dependencies=[Depends(guard)])
    def changes():
        return {"changes": store.changes(), "meta": meta(),
                "refresh_cadence": cfg.methodology["changes"]["refresh_cadence"]}

    # ------------------------------------------------------------------ chat (agent) + web
    from api.chat import register_chat
    register_chat(app, guard, llm)

    @app.exception_handler(QueryError)
    async def query_error(_: Request, exc: QueryError):
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    if WEB.exists():
        app.mount("/static", StaticFiles(directory=WEB), name="static")
        page = _versioned_index(Path(WEB))

        @app.get("/", include_in_schema=False)
        def index():
            # Asset links carry a content hash, so a deploy can never be served stale JS/CSS by Cloudflare's edge or
            # a browser cache (found on deploy: the edge kept the old app.js for 4 hours). The page itself: no-cache.
            return HTMLResponse(page, headers={"Cache-Control": "no-cache"})

    return app


app = create_app()
