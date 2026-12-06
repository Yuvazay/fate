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

**Status: measured on SYNTHETIC data only (2026-12-07).** Real BRSR numbers are still to come.

On 10 fictional BRSR-style filings (`scripts/make_mock_data.py`; ground-truth labels come from
the same source data), extraction with `gemini-3.5-flash-lite`, prompts v2 and page selection
ps-v2 scored **94.3% overall**, and **100% on every field for the 9 filings with a text
layer**. All 12 misses are the one scanned filing, which needs Tesseract OCR (not installed).
Prompts v1 scored 91.9% (see `docs/eval_log.md`). From the same run: 10 accounts ranked, 4 ESG
page announcements detected and classified, and 4 `act_now` briefs and drafts passed
validation (`pending_review`). The HubSpot sync is ready but waits for the `radar_*`
properties. These are synthetic numbers: they show the pipeline works end to end, not real
accuracy.

Reproduce: `python scripts/make_mock_data.py`, then
`radar ingest filings --list data/mock/universe.csv` and the commands below. Serve
`data/mock/web` on 127.0.0.1:8765 for the ESG pages; `--esg-version 2` publishes the news.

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

371 tests: unit tests for unit normalization, quote-on-page validation, range and
cross-field checks, every scoring band and its boundaries, golden reason strings, timing
decay, the priority matrix, dedupe keys, the draft word-count and number-matching validators,
the LLM wrapper (cache, retries, quota stop, repair retries) and the HubSpot client; and
Postgres integration tests that run the whole pipeline (ingest → … → HubSpot task → eval)
twice to prove idempotency, plus every CLI command and every dashboard page. HubSpot, LLMs
and the web are always mocked in tests. Coverage: 93% overall; `scoring/` 99%,
`briefs/validation.py` 99%.

## Owner inputs still needed

Done on 2026-12-07 (delegated in chat): Gemini configured (`docs/quotas.md`), value props
written from facilio.com with URLs (`docs/facilio_value_props.md`, please skim and put your
name in `approved_by`), fit-v1 weights confirmed, news source switched to Bing News RSS
(Google News blocks bots in robots.txt), Streamlit kept as the dashboard.

Still needed:
1. **HubSpot properties.** Create the seven `radar_*` company properties by hand
   (`docs/hubspot_setup.md`), then run `radar sync hubspot --all --check-properties`. A real
   sync would also create the fictional mock companies in your CRM, so run it on real data
   or a test portal.
2. **Real filings.** Put the 100 companies in `data/universe.csv` (`docs/universe.md`), plus
   10 hand-labelled real filings for the real accuracy number.
3. **Gemini daily limit.** Read your project's real limits at
   https://aistudio.google.com/rate-limit and adjust `LLM_DAILY_REQUEST_LIMIT` (currently a
   conservative 200).
4. **Optional:** install Tesseract for scanned PDFs; add Adzuna keys for the jobs signal.

## Layout

See CLAUDE.md section 4. Extra docs: `docs/field_definitions.md`, `docs/scoring.md`,
`docs/signal_taxonomy.md`, `docs/quotas.md`, `docs/hubspot_setup.md`,
`docs/schema_notes.md`, `docs/eval_log.md`.
