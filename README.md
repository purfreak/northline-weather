# Northline hub weather risk

Ask plain-English questions about historical severe weather at Northline Freight's 12 hubs ("Which Midwest hubs get
hit worst in winter?", "ok, and without heat?") and get answers in which **every number is computed from public NOAA
data by deterministic code**, never by the AI. Each answer comes with an evidence panel: ranking, per-hazard
breakdown, "Data note" badges that explain coverage gaps and reporting changes, the data period, the methodology
version and the NOAA sources. Hazards can be toggled and hubs chosen (all, Midwest or any set) without an AI call;
follow-up questions keep those choices. Each answer also gets a **shareable link** that reopens the same result
without any AI call.

- **Data:** NOAA GHCN-Daily (station snow and temperature), NOAA Storm Events (winter-storm and flood reports, reported
  damage) and NHC HURDAT2 (hurricane tracks). Default window 1996–2025. The app runs from a committed snapshot
  (`data/northline.sqlite`, 1.7 MB), so it works when NOAA is down.
- **AI:** Gemini (via `agent/llm.py`) only picks which deterministic tool to call and writes the narrative. A
  grounding check removes any sentence quoting a number that is not in the tool results. Without a key, everything
  except free-text chat still works.
- Design and rationale: [PLAN.md](PLAN.md) (architecture, methodology, milestones) and [DECISIONS.md](DECISIONS.md)
  (every judgment call, D1–D30).

**Status (2026-12-03, feature freeze):** live at **https://northline.dmitriyp.ru** (access code required).
Methodology 1.2.0, snapshot `20261121-47fb577e`. 118 unit tests pass; the live eval set passes 18 of 18 on the web
UI's figures-first path.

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

## Deployment (production: Docker + Cloudflare tunnel)

Production runs on a shared Ubuntu server as its own Compose project (`northline`), bound to **127.0.0.1:8010**. The
server's existing, dashboard-managed `cloudflared` tunnel publishes it: public hostname `northline.dmitriyp.ru` →
`http://localhost:8010`. Cloudflare terminates HTTPS; nothing listens publicly.

```bash
# from a checkout: copy the code (never .env or raw downloads)
rsync -a --delete --exclude /.env --exclude /data/raw/ --exclude /.venv/ --exclude /.git/ \
      --exclude __pycache__/ --exclude /evals/results/ ./ server:northline-weather/
# on the server, once: cp .env.example .env, then set GEMINI_API_KEY, ACCESS_CODE, APP_PORT=8010, COOKIE_SECURE=true
cd ~/northline-weather && docker compose up -d --build     # rebuilds and restarts only the northline project
docker compose ps                                           # expect: northline-app-1 ... (healthy)
```

- Changing `.env` needs `docker compose up -d --force-recreate`. The snapshot is baked into the image, so a data
  refresh is: rebuild the snapshot, rsync, `up -d --build`.
- The app sets its own security headers (CSP, HSTS when `COOKIE_SECURE=true`, nosniff, no framing), so they hold
  behind any proxy.
- The page links its JS and CSS by content hash and is itself sent with `no-cache`, so a deploy is never hidden behind
  Cloudflare's edge cache or a browser cache.
- Rate limits use the real client IP from Cloudflare's `CF-Connecting-IP` header (compose default), never the
  caller-controlled `X-Forwarded-For`.

**Alternative without a tunnel:** Caddy in the same Compose file obtains the certificate itself. Set
`CLIENT_IP_HEADER=` (empty) in `.env` so the Cloudflare header isn't trusted, then
`DOMAIN=weather.example.com docker compose --profile caddy up -d` (needs ports 80 and 443).

## Configuration (`.env`, never committed)

| Variable | Default | Meaning |
|---|---|---|
| `GEMINI_API_KEY` | (empty) | Enables chat. Without it, chat shows "LLM not configured"; tables, links, methodology and tests still work. |
| `LLM_MODEL` | `gemini-3.8-flash` | Gemini model id. |
| `ACCESS_CODE` | (empty = open) | Shared access code required by every `/api` route. |
| `ACCESS_CODE_ATTEMPTS` / `ACCESS_CODE_WINDOW_S` / `ACCESS_CODE_LOCKOUT_S` | 30 / 600 / 120 | This many wrong codes from one client IP within the window lock that IP for the lockout time (HTTP 429, "Too many attempts. Please wait N min and try again."). |
| `CLIENT_IP_HEADER` | `cf-connecting-ip` (compose) | Header with the real client IP. Set it empty when not behind Cloudflare. |
| `APP_PORT` | 8000 | Host port, bound to 127.0.0.1 only (production: 8010). |
| `MAX_INPUT_CHARS` | 500 | Longest accepted question. |
| `CHAT_PER_MINUTE` / `CHAT_PER_DAY` | 6 / 150 | Chat rate limits per client IP. |
| `LLM_DAILY_BUDGET` | 400 | Max LLM calls per day for the whole app (a cost cap). |
| `LLM_THINKING_CHOOSE` / `LLM_THINKING_WRITE` | low / low | Gemini thinking level per step (D26). |
| `MAX_TOOL_ROUNDS` | 2 | Max tool-selection rounds per question (1–3 LLM calls in total). |
| `COOKIE_SECURE` | false | Set to true behind HTTPS. |

Use a key from a paid-tier Google Cloud project in production: on the free tier, Google may use prompts to improve its
products (D14, D28).

## Rebuilding the data

```bash
uv run python -m ingest build                 # download from NOAA, rebuild, diff against the current snapshot
uv run python -m ingest build --offline       # rebuild from files already in data/raw/
uv run python -m ingest discover-zones TX FL  # list forecast zones per state, marking the ones mapped to hubs
```

A build downloads to `data/raw/` (gitignored), validates each file, writes `data/northline.sqlite` atomically, and
records what changed since the previous snapshot (rank moves, new events, coverage). Those changes appear on the
**What changed** page. The snapshot ID changes whenever the data, the config or the computing code changes, so an old
shared link shows "The data has been updated since this link was created". Hubs, stations and zones are in `config/hubs.yaml`;
thresholds and weights are in `config/methodology.yaml`.

## Tests and evals

```bash
uv run pytest                 # unit + API + agent tests (fake LLM; no key or network needed)
uv run python -m evals.run --two-step          # live evals on the web UI's figures-first path (needs the key)
uv run python -m evals.run --only q2_miami     # one or more cases by id prefix; --list shows them
```

The eval set (`evals/cases.yaml`, 12 cases, 18 questions, about 33 LLM calls) covers Dana's questions and follow-ups,
the investment question, off-topic, forecast and non-hub refusals, two prompt injections, and a three-run consistency
check. A case fails if the figures are wrong, a forbidden claim appears, or the model didn't write the summary itself.
The runner stops at the first quota error instead of retrying, and prints correction rounds and latency. Results go
to `evals/results/` (gitignored).

The tests cover the hazard rules (including missing data never counting as zero), fixed normalization, deterministic
tie-breaking, the committee link, grounding, refusals and prompt injection (with a fake LLM), the zero-snow evidence
rule, the reporting-change check, and golden figures from the real snapshot (e.g. Denver had 12 snow days in 2025,
each dated; only Miami flooding is flagged, from 2015).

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

## Known limitations and next steps

What the numbers don't capture (also on the Methodology page):
- **Heat is temperature only.** Days at or above 100 °F; humidity isn't counted, so Miami and Houston heat stress is
  understated (D7).
- **Flooding comes from reports, county-wide.** Large counties (Los Angeles) include areas far from the hub (D6), and
  reports depend on how each NWS office files them. **Miami's flood counts jump in 2015 because of a reporting change**
  (heavy rain at the airport barely changed). The figure stays in the score as published, with a label everywhere; before
  2015 Miami ranked #10 of 12 for flooding (D27).
- **The reporting-change check covers flooding only.** Winter reports would need snow days as their cross-check; not
  built (D27).
- **Miami's winter rests on evidence, not measurements, for half the seasons:** 15 of 30 winters were recorded, all
  with zero snow, so the rest count as zero and say so (D25).
- **Storms at the edge of the 100-mile radius count** (Harvey 2017 for Houston at 99 mi) (D5). Damage is reported
  property damage for all owners, in nominal dollars, often blank, and never in the score (D10).
- **The top three overall are within 0.7 points** (Houston, Dallas, Miami). The order is deterministic but rests on
  the thresholds and equal weights, so the UI marks them "close" (D21).

How the service behaves:
- **Latency is the AI service's.** Figures appear after one call (median 10 s on the free tier, worst 37 s); the
  written summary follows (median 14 s in total). Our computation takes 0.02 s (D26, D28).
- **A shared link shows current numbers.** If the data has been refreshed since the link was made, a banner says so
  and links to What changed; old snapshots aren't kept, so an old link can't show the old numbers (D18).
- **One process, in-memory state.** Chat sessions and rate limits live in memory: a restart clears open
  conversations (figures and links are unaffected), and more than one instance would need a shared store.
- **One shared access code**, no user accounts. Wrong codes are limited per IP (30 in 10 minutes lock it for 2 minutes);
  people behind one office IP share that allowance.
  The counters are in memory and reset on restart.
- **Refresh is manual.** `python -m ingest build` runs on demand; nothing schedules it, and there are no email or
  push alerts (D12).

Next steps, in the order I'd take them:
1. Schedule the monthly refresh on the server, and send the What changed summary to the people who asked for it (Rob).
2. Settle the open questions in DECISIONS.md with the customer: default weights (is winter worth double?), the
   100-mile radius, the 100 °F heat threshold, each hub's county, and whether a stand-in station up to ~20 km away is
   acceptable.
3. Keep old snapshots so a committee link can reproduce the numbers it was made with (an audit trail).
4. Run a small eval subset on a schedule, so a model or provider change shows up as a failed case, not a complaint.
5. Extend the reporting-change check to winter (snow days as the cross-check) and consider a heat index for humid hubs.
