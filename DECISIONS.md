# Decision log

Running log of decisions. Format: **Decision** · Options considered · Why · What we'd ask the customer.
Settled inputs (customer answers, decisions made before the build) are listed at the end for reference.
Thresholds and weights live in `config/methodology.yaml` (versioned) and are served at `/api/methodology`.

---

### D1. GHCN source: NCEI per-station files primary, AWS mirror fallback
- **Options:** AWS Open Data per-station CSVs (fast, ~3 s each); NCEI per-station CSVs (8–80 s each); AWS per-year files (current but ~150 MB each).
- **Why:** measured on 2026-12-02, the AWS per-station files were **last modified 2025-02-09**, with no data after early Feb 2025. NCEI was current to 2026-11-22. Using the mirror would have given silently wrong "last year" answers. Ingest is offline, so NCEI's slowness costs nothing at question time. The ingest stamps "data as of" from each station's last observation and warns on staleness.
- **Ask:** none. Operational note for IT: the refresh job tolerates a slow or unavailable NCEI by retrying and falling back.

### D2. History window: 1996–2025 (30 complete years); winters 1996–97 → 2025–26 (30 seasons)
- **Options:** longer GHCN history (back to the 1940s) for station metrics only; a rolling recent window (e.g. 20 years).
- **Why:** Storm Events coverage of all event types starts in 1996, and HURDAT2 currently ends with the 2025 season. One window for every hazard keeps the composite comparable. 30 years is a standard climate-normal length. Partial 2026 data is shown when asked, labeled partial, and kept out of default rankings.
- **Ask:** would they prefer a recent-years view (e.g. last 10) as the default, to reflect a changing climate?

### D3. Missing data: coverage threshold 90 % per period, 50 % of periods per window, station fallbacks
- **Options:** treat blanks as zero (last year's spreadsheet); impute; drop the hub; fall back to a nearby station.
- **Why:** blanks-as-zero made LA "safest for snow". A period counts only if ≥ 90 % of its days have a valid, quality-passed value from one station. Each hub has an ordered station list. The airport comes first; fallbacks were chosen by measured coverage of the gap years (Denver Central Park, UCLA, Jonesboro, Memphis WFO, U of MN St Paul, Kent, Miami NWSFO). Stations are never mixed within a period, and the station used is recorded per period. Window averages need ≥ 50 % valid periods. Answers always show "based on N of 30".
- **Result:** every hub has ≥ 15 of 30 valid winters. **Miami is exactly at the 50 % threshold (15/30)**, so its winter figure is shown with "based on 15 of 30 winters". Raising the threshold would drop Miami from winter rankings.
- **Ask:** is a station up to ~20 km from the airport acceptable as a stand-in for a hub's weather?

### D4. Winter definition: snow ≥ 1.0 in at the station, or a winter storm / blizzard / ice storm / heavy snow report for the hub's zone
- **Options:** snowfall only; snow depth; cold-temperature days; Storm Events only.
- **Why:** snowfall alone misses ice storms, which hurt southern hubs (Dallas, Memphis, Atlanta). Reports alone depend on NWS reporting practice. The union of distinct days is explainable in one sentence. "Snow days" (station only) is kept as its own sub-metric so "how many snow days did Denver have in 2025" has exactly one answer. 1.0 in is a common operational "plowable" threshold.
- **Known limitation:** 1990s reports were sometimes filed across all of a forecast office's zones (e.g. 3 Winter Storm reports for downtown LA's zone in 1996–97, probably mountain snow). We don't read narratives (D15), so these count as filed: 0.1 winter days/yr for LA, each traceable to an event id.
- **Ask:** at what snowfall does a hub actually slow down? Should extreme cold (e.g. Dallas, Feb 2021) count as winter?

### D5. Hurricane definition: storm centre within 100 miles at ≥ 34 kt, counted once per storm, Atlantic + NE Pacific
- **Options:** 50 mi (only 6 storms each for Miami and Houston in 30 years, too sparse); Storm Events hurricane reports (zone-based, inconsistent); landfall counts.
- **Why:** 100 mi roughly matches the extent of tropical-storm-force winds and gives a usable sample (Miami 17, Houston 13 in 1996–2025). Distance uses track segments, not just 6-hourly points, with dateline handling. NE Pacific is included so LA isn't zero by construction (Hilary 2023 had become post-tropical before reaching LA; under this definition it doesn't count, and its rain appears in flooding).
- **Edge cases:** Harvey 2017 counts for Houston at 99 mi; Cindy 2017 and Alex 2022 at 100 mi. Shown in the evidence list with their distance.
- **Ask:** is 100 miles the right "affects the hub" distance for their operations?

### D6. Flood definition: days on which a Flood / Flash Flood (county) or Coastal Flood (zone) report began
- **Options:** radius around the hub using report lat/lon; heavy-rain days from the station (≥ 2 in).
- **Why:** lat/lon is missing on ~100 % of flood reports before 2005, so a radius would undercount early years. County coding is complete and stable (Miami-Dade = 086 throughout). Counting the begin day avoids multi-day river floods inflating counts.
- **Known limitation:** counties differ in size (LA County includes mountains and desert). Stated on the methodology page.
- **Ask:** do they care about river flooding of access routes, or only flooding at the site?

### D7. Heat definition: max temperature ≥ 100 °F at the station
- **Options:** ≥ 95 °F; heat index; Storm Events heat reports.
- **Why:** at 95 °F Dallas has 66 days/yr and Houston 54, which is ordinary Texas summer, not severe weather. At 100 °F, Dallas has 23/yr, 2.5× the next hub: clear and explainable (it's why Dallas ranks high). Heat reports are filed inconsistently between NWS offices. Limitation: humidity (Miami/Houston) isn't captured.
- **Ask:** do they track heat impact on staff or equipment, and at what temperature?

### D8. Forecast-zone mapping is explicit and time-aware
- **Options:** match zone names by regex; current zone–county correlation file.
- **Why:** zones are renumbered and split over time (Cook 2020, Harris 2018, LA 2022, Seattle three times; one year spells "CENRTRAL COOK", so names aren't reliable keys), and LA County zones include mountains. Name matching would count San Gabriel snowstorms as "Los Angeles". `config/hubs.yaml` lists `(state, zone, valid years)` per hub = the lowland zone(s) covering the hub city's home county. `ingest/discover_zones.py` makes it auditable. The ingest flags any hub-year with zero zone reports as a possible mapping gap.
- **Gap warnings reviewed (first build, 2026-12-03):** 23 hub-years with zero zone reports. 13 are Los Angeles (its lowland zone gets ~1 report/yr). The rest are scattered single years in zones mapped continuously (e.g. Hennepin 2015 and 2017 have no reports at all in the raw files), so these are real, not mapping errors. The audit also showed TX-Z163 "HOUSTON" is Houston *County*: name matching would have been wrong.
- **Known bias:** some hubs map to several zones (Miami, Chicago post-2020), others to one. Counting *distinct days*, not reports, limits that.
- **Ask:** confirm each hub's county (e.g. is the Kansas City hub in Jackson County, or near the airport in Platte?).

### D9. Scoring: frequency, normalized per hazard to the worst Northline hub, equal weights by default
- **Options:** sum raw days (heat swamps hurricanes); average rank (loses magnitude); z-scores (hard to explain); winter weighted ×2 by default.
- **Why:** "100 = the most-affected Northline hub for this hazard" is explainable to a committee and shows *why* A is above B: each hazard's contribution is a visible segment of the bar. The customer is split on winter weight, so the default is neutral and stated, and Marcus can say "weight winter double" (shown as a chip). The winter-only ranking already answers "winter is what kills us". Ties break by score (rounded to 0.1), then name.
- **Ask:** settle default weights with Dana and Marcus. Does winter matter twice as much?

### D17. Fixed normalization: each hazard is scored against the worst of all 12 hubs (user change, 2026-12-03)
- **Options:** normalize to the worst hub *in the current question* (original plan); fixed against all 12.
- **Why:** with per-question normalization the same hub got a different score for "Midwest in winter" than for "all hubs in winter", which is the "different answer depending on how you ask" problem Priya raised. Now a hub's per-hazard score for a given window is the same in every view, and filters only change which hubs are listed. The baseline is per time window (a single winter is compared with all 12 hubs in that same winter). Hubs with insufficient data for a hazard are excluded from the baseline and listed as not ranked. Covered by a test: Midwest-only and all-hub rankings give identical scores for the Midwest hubs.

### D18. Committee link: shareable, LLM-free, snapshot-stamped (user change, 2026-12-03)
- **What:** every answer's evidence panel has **Copy link**. The link encodes the canonical query + the snapshot ID. Opening it renders from the deterministic endpoint, with no LLM call, so Priya gets the identical list in front of the committee. If the live snapshot is newer than the link's, a banner says "Data refreshed since this link was created" and links to What changed.
- **Options:** store answers server-side by ID; keep every old snapshot so old links reproduce exactly.
- **Why:** the query-in-URL approach needs no storage and no accounts and works inside a portal. Keeping old snapshots would reproduce old numbers exactly but adds storage and versioning. The banner makes the change visible and links to the diff, which is enough for v1.
- **Ask:** do they need an old link to show the *old* numbers (audit trail), or is "current numbers + refresh notice" right?

### D19. Winter season with insufficient snow data is insufficient, never "reports only" (user question, 2026-12-03)
- **Why:** if missing station data quietly fell back to storm reports, winter counts would drop exactly in the unmeasured seasons: blank-as-zero in a quieter form. A winter-day value requires sufficient snow coverage for the period. Test: a season with storm reports but < 90 % snow coverage → insufficient.

### D20. Comparisons are computed in core, not by the model (user question, 2026-12-03)
- **Why:** a narrative like "2.5× the next hub" must pass the grounding check. `rank_hubs` and `explain_hub` return, per hazard and for the composite, the ratio and difference to the next-ranked hub and to the median of all 12, pre-rounded as they'd be quoted. The prompt tells the model to quote these fields and never derive numbers. Test: a quoted tool ratio passes; a model-made ratio is stripped.

### D21. Show when adjacent ranks are too close to matter (2026-12-03)
- **Finding:** on the real data, the default all-hazard top three are within 0.7 points (Houston 49.1, Dallas 48.5, Miami 48.4 of 100). The order is deterministic but rests on methodology choices (thresholds, radius, equal weights).
- **Decision:** when two adjacent hubs differ by < 2 points, the evidence panel marks them "close", and the narrative can quote the precomputed difference. This guards against a committee reading #1 vs #3 as a real gap.
- **Ask:** is a "close" band useful, or would they rather see tiers (high / medium / low)?

### D10. Reported damage shown separately, never in the score
- **Why:** Priya asked "frequency or cost?", and Marcus said there's no per-hub cost data. Storm Events `DAMAGE_PROPERTY` is all property in the county/zone, often blank, nominal dollars, so it's labeled as such. Blank = unknown (never 0), and the count of unestimated events is shown.

### D11. Evidence, not recommendation
- **Why:** the service ranks and explains. "Should we invest in Miami?" gets a fixed server-written line ("that's a decision for the committee") plus the evidence. Investment depends on things we don't see (capacity, lease, revenue), and a tool that recommends would be shouted at like the people it replaces.
- **Ask:** would a structured "evidence pack per hub" for the committee be useful?

### D12. "Tell me when something changes" = monthly refresh + diff view
- **Options:** email/push alerts; per-user watch lists.
- **Why:** the sources update monthly at best (Storm Events lags ~3 months, HURDAT2 yearly). A diff per refresh (rank moves, new events, metric changes ≥ 5 %, coverage changes, window roll-forward) in a What changed view + `/api/changes` gives Rob what he asked for without accounts or notification infrastructure. Push can be added in the portal later.
- **Ask:** which changes would they act on? Who should be told?

### D13. Follow-ups via a structured query state, canonicalized server-side
- **Why:** "ok, and without heat?" must re-run *the same* ranking minus heat. The session stores `QueryState`. The model emits full new tool arguments, the server canonicalizes them (defaults, sorted lists, expanded regions) and shows what changed. Canonicalization also makes Priya's repeated question produce identical arguments even if the model phrases them differently.

### D14. LLM integration: Gemini Interactions API, manual tool loop, forced tool choice, no temperature
- **Options:** `generate_content` with automatic function calling; Interactions API.
- **Why:** Google's current docs (read 2026-12-02) call the Interactions API GA and "recommended for all new projects", and `generate_content` legacy. SDK pinned at `google-genai==3.6.1` (latest on PyPI, 2026-11-18). A manual loop is where the iteration cap, read-only dispatch and argument validation live. Docs state Gemini 3.6+ **ignores** custom temperature/top_p/top_k and says to remove them, so none is set; reproducibility comes from the deterministic core. `thinking_level: "low"` for speed (default is medium). `previous_interaction_id` is used only within one question's tool loop. Conversation memory is our own `QueryState`, so the provider isn't the source of truth (switching providers = changing `agent/llm.py`).
- **Free tier note:** prompts on the free tier may be used by Google to improve its products, and are stored server-side for 1 day by default. That's acceptable here, because questions are about public weather data. Production would use the paid tier (no training use; retention configurable).

### D15. Deterministic refusals
- **Why:** off-topic, forecasting, non-hub locations and override attempts route to `scope_note(reason)`, and the **server** writes the refusal text. The model can't be argued into writing a poem, because it never gets a free-text turn when it declines. Data answers can't be "pretend Dallas is safest": rankings come from tools, and the narrative is grounding-checked.

### D16. Storage: SQLite
- **Why:** the data is small (few MB) and read-mostly, the standard library handles it, it's a single file to commit and ship, and queries are simple aggregates over ~10⁴ rows. DuckDB would only matter for much larger analytical scans. Nothing found that justifies switching.

---

## Settled inputs (from the customer and the brief)
12 hubs (Atlanta is the 12th), city level · Midwest = Chicago, Minneapolis, Kansas City, Columbus · "last year" = calendar year; winter = Nov–Mar as one season · hazards: winter, hurricanes, flooding, heat · rank on frequency, losses shown separately · no internal closure data · forecasting and voice out of scope · Python 3.12 / FastAPI / Gemini / SQLite · offline-first snapshot · deploy via Docker + Caddy, deployment itself confirmed separately.

## D22. Snapshot ID covers data, config, cutoff and computing code (2026-12-03)
The snapshot ID is `<station data date>-<hash>`, where the hash covers the config, every raw input file, the as-of cutoff
and the source of the modules that compute the numbers (`core/hazards.py`, `geo.py`, `periods.py`, `ingest/parse.py`,
`ingest/build.py`). So a committee link (D18) flags "data refreshed" whenever its figures *could* differ, including after
a bug fix in the hazard rules, not only after new NOAA data. Changes to ranking/presentation code (`core/analysis.py`)
are covered by the methodology version instead.

## D23. What changed: how the diff works and the demo history (2026-12-03)
`python -m ingest build` diffs the new snapshot against the one it replaces, using the same deterministic core as the
answers, and stores the result (plus all earlier history) in the new snapshot's `changes` table. Recorded per refresh:
the comparison header, window roll-forward, methodology version, coverage (a hub entering or leaving a ranking, or the
number of *missing* periods changing; the window simply growing is not news), rank moves in the default overall and
per-hazard rankings, per-hazard averages moving at least 5%, and new hazard days/passes dated after the previous
snapshot's data cut-off. New events include the current, incomplete year: such periods never get a value (they are
insufficient until complete) but keep their dated evidence so this view can list them.

There has only been one real build so far, so the committed history comes from a **simulated earlier refresh**: the same
raw files cut at 2025-06-30 (`--as-of 2025-06-30 --note "simulated earlier refresh: ..."`), then the current build on top.
The note is stored with that snapshot and shown in a warning box on the page, so nobody mistakes it for a real past
release. Most of its 12 rank moves are one effect: Miami's winter coverage reaches 15 of 30 when winter 2025-26 is added
(D3), Miami enters the overall ranking at #3, and everyone below moves down one place.

## D24. A winter-only question defaults to winter seasons (2026-12-03)
Found in the live check: for "Which Midwest hubs get hit worst in winter?" the model left out the period type, and the
default (calendar years) produced "13.9 winter days per year, 28 of 30 years". That number is right, but it's in the
wrong unit for a winter question: a calendar year splits each winter in two. The fix is deterministic, in
`canonicalize`: a ranking or damage query whose only hazard is winter defaults to Nov–Mar seasons. An explicit
`kind: "year"` is still honored. The tool description says the same, so the model and the code agree.
