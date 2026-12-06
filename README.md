# Facilio Account Radar

BRSR-backed account intelligence with signal-triggered outreach. Find listed Indian accounts
that fit (evidence from their BRSR filings), detect when they are ready to buy (signals), and
hand a sales rep a brief and a draft with a page-level source for every claim. **Nothing is
ever sent automatically**: drafts are `pending_review` until a human approves them.

How it is built is specified in [CLAUDE.md](CLAUDE.md) (the source of truth).

## Proof metric

> 100 listed accounts analyzed from BRSR filings, extraction accuracy of **X%** on 10
> hand-labelled filings (reported per field), top 25 ranked with page-level evidence, 10
> briefs and 10 signal-triggered drafts, all synced to HubSpot and visible on a live dashboard.

**Status: not yet measured.** The pipeline is built and tested against a synthetic fixture
filing; the real numbers need the owner inputs listed below. Report real numbers only.

## Pipeline

```
FIT     ingest PDFs → parse (text, OCR fallback, tables) → candidate pages → LLM extraction
        (page + verbatim quote per value) → validation → rules-based fit score + reason
TIMING  news / ESG page diff / jobs (top 25 only) → classify → dedupe → decay on read
ACTION  fit gated by timing → act_now → brief + <100-word draft (validated) → HubSpot task
```

The LLM only extracts, classifies and drafts prose. Every score is a deterministic,
unit-tested Python rule (`src/radar/scoring`).

## Setup

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev,dashboard]"
copy .env.example .env        # then fill in keys and daily ceilings
docker compose up -d postgres
.venv\Scripts\radar db upgrade
```

Free tiers / local only. Each metered API (Gemini, Groq, Adzuna, HubSpot) refuses to run
until you set its daily ceiling in `.env` from a limit you verified (`docs/quotas.md`).
Ollama is local and unmetered. Tesseract is only needed for scanned pages; without it those
pages are flagged `ocr_failed` instead of silently skipped.

## Run

```powershell
radar ingest filings --list data/universe.csv
radar parse --all
radar extract --all --prompt-version v1
radar validate --all
radar eval label-import
radar eval run --prompt-version v1 --log "baseline" --decision keep
radar score fit --all
radar signals run --top25
radar score priority --all
radar brief generate --company-id N
radar draft generate --brief-id N
radar sync hubspot --all --check-properties
radar sync hubspot --all
radar report funnel
streamlit run dashboard/app.py
```

Every command is idempotent, supports `--dry-run` (no writes, no LLM/API calls), logs to
`workflow_runs`, and prints a summary with today's quota use.

## Tests

```powershell
docker compose --profile test up -d postgres_test   # throwaway DB on port 5433
.venv\Scripts\pytest --cov=radar
```

353 tests: unit tests for unit normalization, quote-on-page validation, range and
cross-field checks, every scoring band and its boundaries, golden reason strings, timing
decay, the priority matrix, dedupe keys, the draft word-count and number-matching validators,
the LLM wrapper (cache, retries, quota stop, repair retries) and the HubSpot client; and
Postgres integration tests that run the whole pipeline (ingest → … → HubSpot task → eval)
twice to prove idempotency, plus every CLI command and every dashboard page. HubSpot, LLMs
and the web are always mocked in tests. Coverage: 93% overall; `scoring/` 99%,
`briefs/validation.py` 99%.

## Owner inputs still needed (CLAUDE.md 18)

1. **`docs/facilio_value_props.md`** — module names and claims copied from Facilio's public
   site, with URLs, then `approved_by`/`approved_on`. Briefs and drafts refuse to run until then.
2. **Target sectors and fit weights** — `docs/scoring.md` uses the CLAUDE.md starting values.
3. **`data/universe.csv`** — the 100 companies (or the selection criteria, `docs/universe.md`).
4. **Dashboard framework** — Streamlit is built; say if you want Next.js instead.
5. **Verified free-tier limits** in `docs/quotas.md`, then the ceilings in `.env`.
6. **A news source that robots.txt allows** — Google News blocks `/rss/search` for all bots
   (see `docs/signal_taxonomy.md`); the news signal skips until a replacement is chosen.
7. **HubSpot**: create the private app and the seven `radar_*` properties by hand
   (`docs/hubspot_setup.md`).
8. **10 hand-labelled filings** (`data/eval/README.md`) for the accuracy number.

## Layout

See CLAUDE.md section 4. Extra docs: `docs/field_definitions.md`, `docs/scoring.md`,
`docs/signal_taxonomy.md`, `docs/quotas.md`, `docs/hubspot_setup.md`,
`docs/schema_notes.md`, `docs/eval_log.md`.
