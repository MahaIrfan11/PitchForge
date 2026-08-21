# PitchForge

Finds PR leads for a company and writes a pitch for each one.

Point it at a company's website. It checks whether they're worth pitching (size, story signals, existing press coverage), finds a recent news story they could credibly comment on, then writes a pitch and has a second AI pass try to kill it before handing it back.

## What it does

1. **Qualify** — scrape the company's site, pull out real story signals (funding, awards, hires, launches — each backed by a verbatim quote), check existing press coverage, and score it PITCH / MAYBE / SKIP / LOW_DATA.
2. **Hook** — search recent news in their sector for something timely they can speak to.
3. **Pitch** — write a pitch, have a second AI critique it like a skeptical editor, revise up to 3 rounds.

## Specs

**Backend** — Python 3.11+, FastAPI, Pydantic v2, SQLModel over SQLite. `httpx` + `trafilatura`/`selectolax` for scraping, `python-dateutil` for date handling.

**Frontend** — React 18, TypeScript, Vite.

**LLM** — Anthropic or OpenAI (pick with an API key, or force one with `PITCHFORGE_LLM_PROVIDER`), with a built-in offline heuristic extractor as a no-key, no-cost fallback.

**News/coverage** — GDELT and Google News RSS, both free and keyless. No paid provider is wired in yet (see "What's next").

**Storage** — a single local SQLite file (`pitchforge.db`), no external database required.

## Setup

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
pip install -e .
cp .env.example .env
```

Add an API key to `.env` (Anthropic or OpenAI) to use a real model, or leave it blank to run fully offline with the built-in heuristic extractor — no key, no cost.

## Running

```bash
# backend
uvicorn pitchforge.api:app --reload --port 8000

# frontend (separate terminal)
cd frontend
npm install
npm run dev
```

Open the frontend at `http://localhost:5173`. Or hit the API directly:

```bash
curl -X POST http://127.0.0.1:8000/pipeline \
  -H "Content-Type: application/json" \
  -d '{"url": "https://example.com"}'
```

## API

| Endpoint | Description |
|---|---|
| `GET /health` | Status check — reports which LLM is active (`anthropic`, `openai`, or `heuristic (offline)`) and a couple of key settings. Useful for confirming your API key was actually picked up before running anything real. |
| `POST /qualify` | Task 1 only: scrape the site, extract story signals, check press coverage, return a verdict. Does not search for a hook or write a pitch. Body: `{"url": "https://..."}`. |
| `POST /pipeline` | The full pipeline: qualify, then search for a timely hook, then write and critique a pitch. Same body as `/qualify`. This is what the frontend uses for a single lead. |
| `POST /pipeline/batch` | Runs `/pipeline` for several URLs, one after another (sequential, not parallel — the news providers rate-limit per IP), and returns them ranked best-first. Body: `{"urls": ["https://...", "https://..."]}`, up to 25 at a time. |
| `GET /runs` | Paginated list of previously stored runs, ranked best-first. Query params: `limit`, `offset`, `label` (filter to `PITCH`/`MAYBE`/`SKIP`/`LOW_DATA`). Powers the History tab. |
| `GET /runs/count` | Total number of stored runs matching an optional `label` filter — used to work out how many pages exist for `/runs`. |
| `GET /runs/{run_id}` | Fetch one previously stored run by its id. 404 if it doesn't exist. |

Every run returned by any of these (single or in a list) is the same `LeadRun` shape: the qualify verdict, the hooks found, and the pitch result, all in one object.

## What's next

This works end to end, but it's a first version. Roughly in order of impact:

**Backend**
- Only the top hook gets a pitch written. Draft pitches for the top 2–3 hooks and let the user pick, instead of committing to one.
- Coverage checking relies on two free, keyless sources (GDELT, Google News RSS). Adding a paid provider (NewsAPI, Bing News) would catch outlets those two miss and reduce false "no coverage" reads.
- No caching — the same company re-run twice re-scrapes and re-queries everything from scratch. Caching scrape + coverage results for a day or two would cut cost and GDELT rate-limit risk on repeated runs.
- `/pipeline/batch` runs sequentially to respect rate limits. Smarter concurrency (parallel scraping, serialized only on the GDELT calls specifically) would speed up large batches.
- No outcome feedback loop. There's no way to mark "this pitch was actually sent" or "this landed coverage," so nothing here ever learns from real results.
- Ranking weights (label rank, hook count, signal count) are hardcoded. Making them configurable would let an agency tune what "best lead" means for them.

**Product**
- No accounts, teams, or multi-tenancy — one shared local database, no login.
- No CRM-style workflow: nothing tracks a lead moving from "found" to "sent" to "landed," no owner assignment, no notes.
- No notifications — a good PITCH lead just sits in the history tab until someone checks.

**Ops**
- SQLite + local dev only. No Docker, no deployment config, no CI.
- No cost tracking per run — worth knowing before scaling up real LLM usage.
