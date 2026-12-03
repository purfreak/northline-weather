# Northline hub weather risk

Ask plain-English questions about historical severe weather at Northline Freight's 12 hubs ("Which Midwest hubs get
hit worst in winter?", "ok, and without heat?") and get answers in which **every number is computed from public NOAA
data by deterministic code**, never by the AI. Each answer comes with an evidence panel: ranking, per-hazard
breakdown, coverage warnings, data-as-of date, methodology version and source links. It also gets a **shareable link**
that reopens the same result without any AI call.

- **Data:** NOAA GHCN-Daily (station snow and temperature), NOAA Storm Events (winter-storm and flood reports, reported
  damage) and NHC HURDAT2 (hurricane tracks). Default window 1996–2025. The app runs from a committed snapshot
  (`data/northline.sqlite`, 1.7 MB), so it works when NOAA is down.
- **AI:** Gemini (via `agent/llm.py`) only picks which deterministic tool to call and writes the narrative. A
  grounding check removes any sentence quoting a number that is not in the tool results. Without a key, everything
  except free-text chat still works.
- Design and rationale: [PLAN.md](PLAN.md) (architecture, methodology, milestones) and [DECISIONS.md](DECISIONS.md)
  (every judgment call, D1–D27).

## Quick start

```bash
cp .env.example .env          # then put your key in GEMINI_API_KEY= (optional)
docker compose up             # http://localhost:8000
```

Without Docker (Python 3.12, [uv](https://docs.astral.sh/uv/)):

```bash
uv sync
uv run uvicorn api.main:app --reload    # http://localhost:8000
```

Deployment on a server with HTTPS (Caddy obtains the certificate):

```bash
# .env: set ACCESS_CODE (shared code for the team) and COOKIE_SECURE=true
DOMAIN=weather.example.com docker compose --profile deploy up -d
```

## Configuration (`.env`, never committed)

| Variable | Default | Meaning |
|---|---|---|
| `GEMINI_API_KEY` | (empty) | Enables chat. Without it, chat shows "LLM not configured"; tables, links, methodology and tests still work. |
| `LLM_MODEL` | `gemini-3.8-flash` | Gemini model id. |
| `ACCESS_CODE` | (empty = open) | Shared access code required by every `/api` route. |
| `MAX_INPUT_CHARS` | 500 | Longest accepted question. |
| `CHAT_PER_MINUTE` / `CHAT_PER_DAY` | 6 / 150 | Per-client chat rate limits. |
| `LLM_DAILY_BUDGET` | 400 | Max LLM calls per day for the whole app (free tier). |
| `LLM_THINKING_CHOOSE` / `LLM_THINKING_WRITE` | low / low | Gemini thinking level per step (D26). |
| `MAX_TOOL_ROUNDS` | 2 | Max tool-selection rounds per question (1–3 LLM calls in total). |
| `COOKIE_SECURE` | false | Set to true behind HTTPS. |

On the Gemini free tier, Google may use prompts to improve its products (see D14). Don't type confidential information.

## Rebuilding the data

```bash
uv run python -m ingest build                 # download from NOAA, rebuild, diff against the current snapshot
uv run python -m ingest build --offline       # rebuild from files already in data/raw/
uv run python -m ingest discover-zones TX FL  # list forecast zones per state, marking the ones mapped to hubs
```

A build downloads to `data/raw/` (gitignored), validates each file, writes `data/northline.sqlite` atomically, and
records what changed since the previous snapshot (rank moves, new events, coverage). Those changes appear on the
**What changed** page. The snapshot ID changes whenever the data, the config or the computing code changes, so an old
shared link shows "Data refreshed since this link was created". Hubs, stations and zones are in `config/hubs.yaml`;
thresholds and weights are in `config/methodology.yaml`.

## Tests and evals

```bash
uv run pytest                 # unit + API + agent tests (fake LLM; no key or network needed)
uv run python -m evals.run    # live evals against Gemini (needs the key; small and throttled for the free tier)
```

The tests cover the hazard rules (including missing data never counting as zero), fixed normalization, deterministic
tie-breaking, the committee link, grounding, refusals and prompt injection (with a fake LLM), and golden figures from the
real snapshot (e.g. Denver had 12 snow days in 2025, each dated).

## API

All `/api` routes need the access code (header `x-access-code`, or the cookie set by `POST /api/login`) when
`ACCESS_CODE` is set. Each answer envelope is `{query, link: {q, snap}, result, meta}`.

| Route | What it returns |
|---|---|
| `GET /health` | Liveness, snapshot ID, whether the LLM is configured |
| `GET /api/meta` | Hubs, hazards, regions, default window, data as of |
| `GET /api/methodology` | Methodology document, hub/station/zone mapping, sources |
| `GET /api/rankings?hazards=&weights=winter:2&region=&hubs=&kind=&start=&end=` | Ranking with per-hazard scores and comparisons |
| `GET /api/hubs`, `GET /api/hubs/{id}` | Hub list; why a hub ranks where it does |
| `GET /api/hubs/{id}/detail?metric=snow_days&kind=year&start=2025&end=2025` | Per-period values with every counted day (`metric` also `heavy_rain_days`; flood detail shows heavy-rain days alongside) |
| `GET /api/damage` | Reported property damage (shown separately, never in the score) |
| `GET /api/query?q=<link>&snap=<id>` | Reopen a shared link deterministically (no LLM) |
| `GET /api/changes` | What changed between snapshots |
| `POST /api/chat` | `{message, session_id, two_step}`: plain-English question, including follow-ups. With `two_step`, returns the figures after one LLM call plus a `narrative_pending` token |
| `POST /api/chat/narrative` | `{session_id, token}`: the written summary for a two-step answer (same grounding check) |
| `POST /api/chat/state` | Keep the chat's current question in sync after UI-only edits |

Interactive docs: `/docs`.

## Layout

```
config/    hubs.yaml, methodology.yaml       ingest/  fetch, parse, build, diff (NOAA -> SQLite)
core/      periods, geo, hazards, query,     api/     FastAPI app, security, chat endpoint
           analysis, grounding, store        agent/   LLM wrapper, tools, prompts, loop
web/       index.html, styles.css, app.js    tests/   pytest suite      evals/  live LLM evals
data/      northline.sqlite + snapshot.json  deploy/  Caddyfile
```
