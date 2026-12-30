# Waterfall CRM — project brief

Outreach pipeline + thin CRM built on treg:
**source (Google Maps or CSV) -> find people -> waterfall email enrichment -> verify -> score -> draft -> track -> report**

Lineage: this rebuilds the Integrus n8n pipeline (`~/Documents/Integrus/pipeline/`: form -> Apify Google Maps scraper per metro -> Google Sheets) as code on treg, then adds what Integrus stopped short of: contacts, emails, verification, scoring, drafts, CRM, and a per-provider report.

Purpose: portfolio project for a Clay (GTM data enrichment) recruiter screen. It demonstrates waterfall enrichment, signal-based prospecting, and the hard problems: **data accuracy and cost per correct hit**.

## Commands
```
uv run pytest
uv run outreach serve                     # builds web/ then serves UI + API at http://127.0.0.1:8000
npm --prefix web run dev                  # UI dev server with live reload at :5173 (proxies /api to :8000)
npm --prefix web run typecheck
uv run outreach campaign "HVAC contractor" -m "Abilene, TX, USA" -m "Austin, TX, USA" --max-spend 0.02
uv run outreach import leads.csv          # company, domain, [person_name, title, notes]
uv run outreach find-people --keep 2
uv run outreach enrich --max-spend 0.25   # --benchmark asks every provider
uv run outreach check                     # hand-verify hits -> accuracy
uv run outreach score && uv run outreach list --reasons
uv run outreach draft <person_id>
uv run outreach mark <id> contacted | follow-up <id> +5 | due | note <id> "..."
uv run outreach report                    # -> docs/report.md
uv run outreach export                    # -> data/contacts.csv (paste into Sheets)
uv run outreach balance
```

## Layout
- `src/outreach/treg_client.py` — the ONLY module that talks to treg (httpx -> `POST|GET https://treg.to/call/<tool_id>`)
- `providers.py` — per-capability provider lists (list order = waterfall order), request builders, parsers written against `docs/samples/*.json`
- `waterfall.py` — try in order, stop at first validated hit, log every attempt, read/write `api_cache`
- `budget.py` — per-run `--max-spend`; a call is refused before it's made if its catalog price would cross the cap
- `pipeline.py` — campaign/import/find_people/enrich steps; each only processes rows not yet done (re-runs resume)
- `scoring.py`, `drafting.py` (+ `templates/`), `report.py`, `db.py`, `cli.py`
- `api.py` — FastAPI JSON API for the UI; also serves the built UI from `web/dist`. `jobs.py` — background search worker (one at a time; pause/resume; estimates)
- `web/` — React + TypeScript + Vite UI on Kumo (`@cloudflare/kumo`, standalone CSS, no Tailwind; light only; surfaces, brand blue and type sizes are overridden at the top of `src/styles.css`) (`src/api.ts` is its only door to the API; `public/cities.txt` feeds city autocomplete)

## treg facts (verified with real calls, 2026-10-07)
- Auth: header `X-Treg-Token`; this token bakes in team `prysma` (no `X-Treg-Org` needed).
- Response headers: `X-Treg-Cost-Micro` (actual charge — matched `treg balance` exactly), `X-Treg-Call-Id`, `X-Treg-Error` (treg's own refusals only), `X-Treg-Served-By` (routed endpoints).
- 401 `{"detail": "invalid token"}` = our key was rejected (`BadToken`): stop, show it, get a new key from treg.to. (Seen 2026-12-29.)
- **Free calls (treg.to/free, wired in 2026-12-29):** only ids ending in `:free` are free, and they never bill; a call past its limit is refused. Limits: 350/day and 50/hour per team, 30/day per people or maps endpoint, reset 00:00 UTC; a miss still counts. We use maps (one page of 20, so only searches of 20 or fewer per city), people search, email find and verify (`FREE_*` in `providers.py`; `pipeline.py` sets the order). A refused free tool is skipped until treg's `Retry-After` (15 min if none) and the paid providers take over. Benchmarks don't use them.
- **Phone numbers are not free:** `treg.people.phone.find:free` answers `sponsored_not_offered`. Paid `treg.people.phone.find` starts at $0.001 per hit with a LinkedIn URL, $0.0048 with name + domain, and can climb to $0.90, so cap it with `X-Treg-Route-Max-Cost` (we use 0.02).
- **Optional lookups** (Search page checkboxes, `pipeline.EXTRAS`): `treg.people.phone.find` (max $0.02), `treg.people.email.find.personal` (max $0.005, LinkedIn URL only), `treg.companies.enrich` (free first, then max $0.002). Free calls left today: `GET /catalog/endpoints/<id>` -> `endpoint.daily_free.left`.
- **Search filters** (`scoring.filtered_out`): max employees, min rating, min/max reviews. A business that fails stays in its group with `campaign_companies.skipped` = the reason, and later steps ignore it. Rating and reviews are checked before any lookup; size right after the people search, whose $0 answers usually carry it (`providers.PEOPLE_SIZE`), else `treg.companies.enrich`. Unknown sizes are kept. A range that overlaps the limit is kept too.
- **No city = spread over big cities.** Maps has no nationwide search ("HVAC contractor in USA" returned almost only Maui), so `maps_campaign` takes up to 20 places from each of the biggest cities in `web/public/cities.txt`.
- 402 = out of balance -> stop the run. 503 `provider_capacity_unavailable` -> next provider. A 4xx is usually our params.
- Providers in use (prices per hit; misses free unless noted):
  - maps: `anyapi.google.serp.maps` POST `{query, location, limit<=20}` $0.00175/call. Don't send `placeMinimumStars`/`website` filters (pricier source).
  - people: `quickenrich.people.search` $0 -> `dropleads.people.search` $0 -> free search -> `leadocean.people.search` GET `{domain, limit<=10}` $0.001 per person returned (we ask for 5), empty answers free. Replaced `leadsforge.people.search` on 2026-12-29: it bills $0.0245 per call even when it finds nobody.
    `getleadsio.people.decision_makers` returned nothing for SMBs and its `limit` defaults to 5000 billed records — not used.
  - email: `quickenrich.people.email.find` GET $0.00483 (needs first+last) -> `trykitt` POST $0.005 -> `tomba` GET $0.0089 -> `hunter` GET $0.0245.
  - verify: routed `treg.people.email.verify` with `X-Treg-Route-Max-Cost: 0.01` (served by trykitt, $0.0015).
- **Known data-quality trap:** people providers matched `qualitycool.com` to a company in Summerfield, NC, while the Maps listing is in Abilene, TX. Domain-only matching can attach the wrong company's people; `scoring.location_conflict` flags it.

## Guardrails
- Never put the token or any secret in code or git. `.env` (gitignored) holds `TREG_TOKEN`; `.env.example` documents it.
- Drafts only. Nothing sends email or messages; the user sends manually and runs `outreach mark <id> contacted`.
- No LinkedIn or platform scraping. Provider APIs via treg, user-supplied data, and public pages only.
- Spend small (started with $1.00 of credit). Always pass `--max-spend`; caching means re-runs never pay twice. Check `outreach balance` often.
- Don't guess response formats: make a real call, save it to `docs/samples/<tool_id>.json`, and write the parser plus a test against it.

## Original brief (condensed)
- Goal: signal -> enrich (provider waterfall) -> score -> draft outreach -> track in a thin CRM. The interesting work is upstream: per-provider hit rate, cost, and latency, logged and reported.
- Lead type: local businesses by category + metro (the Integrus use case); a CSV list of companies can also be imported.
- Report = per provider: attempts, hit rate, avg latency, cost/attempt, cost/hit, rank, plus hand-checked accuracy. Never report hit rate alone as "quality".
- MVP done when: 30–50 real leads enriched through a 3–4 provider waterfall; every attempt logged; a report with hit rate, cost/hit, latency, and accuracy per provider; leads scored with reasons; drafts for the top ones; CRM status/notes/follow-ups; a README with results and lessons.
- Stretch: signal ingestion (career-page watcher, the treg `lead-signals` skill), routed `treg.people.email.find` as a baseline vs. our own waterfall, a simple web view.
- Interview line: "Hit rate isn't the same as accuracy, and cost per correct result is what actually decides provider order."
