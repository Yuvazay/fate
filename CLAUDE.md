# CLAUDE.md — Facilio Account Radar

BRSR-backed account intelligence with signal-triggered outreach.
This file is the single source of truth for how this project is built. Read it fully before writing or changing any code. If a request conflicts with this file, say so and ask before proceeding.

---

## 1. Project summary

**One-line pitch:** Find accounts that fit (BRSR evidence), detect the moment they are ready to buy (signals), and hand the sales rep a brief and a draft with proof for every claim.

**Who it is for:** A sales rep (and the Facilio sales/marketing team) selling facility operations, maintenance and energy management software to large listed Indian companies.

**Core insight:** BRSR (Business Responsibility and Sustainability Reporting) filings are public admissions of what listed Indian companies struggle to measure. Gaps in the filing are read as buying intent.

**Pipeline in three layers:**

1. **FIT** — Which accounts match? Extract structured facts from BRSR/annual-report PDFs, store each with page number + quote + confidence, and score fit with rules.
2. **TIMING** — Is now the right moment? Detect signals (news, ESG page changes, facility-management hiring), classify, dedupe, decay by age.
3. **ACTION** — What should the rep do? Priority = Fit gated by Timing. High fit + live signal produces a HubSpot task, a sales brief and a draft email under 100 words, for human review only.

**Output:** Postgres → HubSpot sync → dashboard with evidence drill-down (click a score, see the PDF page and quote it came from).

**Proof metric (goes in README):**
> 100 listed accounts analyzed from BRSR filings, extraction accuracy of X% on 10 hand-labelled filings (reported per field), top 25 ranked with page-level evidence, 10 briefs and 10 signal-triggered drafts, all synced to HubSpot and visible on a live dashboard.

---

## 2. Hard rules (never break these)

1. **No auto-send.** The system never sends an email, message or sequence. It creates drafts and HubSpot tasks only. A human reviews and sends.
2. **No guessed emails.** Never generate, infer or pattern-guess an email address. Use only contacts that already exist in HubSpot or are manually entered.
3. **No paid services.** Free tiers, open-source tools and local models only. If a free quota is exhausted, stop and report; do not switch to a paid plan or paid API key.
4. **The LLM never computes a score.** The LLM extracts facts, classifies signals and drafts text. All scores come from deterministic, unit-tested Python rules.
5. **Never invent facts.** Missing data is stated as missing ("not disclosed", "not found"), never guessed or estimated. Every extracted value must carry a source page and a quote from the document.
6. **Never invent Facilio product claims.** Module names and claims come only from `docs/facilio_value_props.md`, which is written from Facilio's public website and approved by the user. If a module or claim is not in that file, it must not appear in a brief or draft.
7. **Never fabricate case studies.** Include a case study only if a real, public, citable one exists (with URL). Otherwise omit the section.
8. **Public sources only.** Use publicly available BRSR/annual-report PDFs. Respect each site's `robots.txt` and rate limits. Identify the scraper with a clear User-Agent. Do not bypass logins, paywalls or CAPTCHAs.
9. **No secrets in code or git.** API keys live in `.env` (gitignored). Provide `.env.example` with placeholder names only.
10. **Human-in-the-loop for outreach.** Every draft has status `pending_review` until a human marks it `approved` or `rejected`.
11. **Do not edit raw filings.** Files in `data/filings/` are originals; work on derived outputs only.
12. **Privacy.** Do not collect personal data on individuals beyond business contact details already present in HubSpot.

---

## 3. Tech stack (free tier only)

| Concern | Choice | Notes |
|---|---|---|
| Language | Python 3.11+ | Single language for pipeline, scoring, evals, API |
| PDF text extraction | PyMuPDF (`fitz`), pdfplumber | PyMuPDF for speed and page text; pdfplumber for tables |
| OCR (scanned pages only) | Tesseract via `pytesseract` | Local, free. Run only when a page has no extractable text |
| LLM (extraction, classification, drafting) | Provider-agnostic wrapper. Default: Gemini API free tier. Alternatives: Groq free tier, local Ollama | Never hard-code one provider. See section 8 |
| Output validation | Pydantic v2 | Every LLM response is parsed into a schema; invalid output is rejected and retried |
| Database | PostgreSQL 16 in Docker | Optional hosted copy on Neon or Supabase free tier |
| DB access | SQLAlchemy 2 + Alembic migrations | Migrations are versioned; never hand-edit schema in prod |
| News signals | Google News RSS via `feedparser` | No API key |
| Jobs signals | Adzuna API free tier (India) | Top 25 accounts only |
| ESG page diff | `requests` + `beautifulsoup4` + `hashlib` + `difflib` | Respect robots.txt |
| CRM | HubSpot free CRM via private-app token | Companies, tasks, notes, custom properties |
| Orchestration | Python CLI (Typer) scheduled by GitHub Actions cron; n8n self-hosted (community edition) optional | Prefer scripts for testability; n8n only for visual workflow glue |
| Dashboard | Streamlit (default, faster) or Next.js on Vercel hobby plan | Decide in Week 8; both read from Postgres/API |
| Tests | pytest, pytest-cov | Scoring and validation must be well covered |
| Lint/format | ruff, black, mypy (where practical) | Run before every commit |
| CI | GitHub Actions | lint + tests on every push |
| Container | Docker Compose | Postgres, (optional) n8n |

**Free-tier caution:** Quotas and plan limits change. Before depending on any service's limit (Gemini, Groq, Adzuna, HubSpot custom properties, Vercel), check its current documentation and record the verified limit in `docs/quotas.md` with the date checked.

---

## 4. Repository layout

```
facilio-account-radar/
├── CLAUDE.md                     # this file
├── README.md                     # proof metric, demo, setup, results
├── .env.example
├── docker-compose.yml            # postgres (+ optional n8n)
├── pyproject.toml
├── Makefile                      # common commands
├── alembic/                      # DB migrations
├── data/
│   ├── filings/                  # raw PDFs (gitignored), named {isin_or_ticker}_{FY}.pdf
│   ├── text_cache/               # per-page extracted text (gitignored)
│   └── eval/
│       ├── labels/               # 10 hand-labelled filings, one JSON each
│       └── README.md             # labelling guide
├── docs/
│   ├── facilio_value_props.md    # APPROVED product claims only (source of truth)
│   ├── field_definitions.md      # exact definition of each extracted field
│   ├── scoring.md                # weights and rationale
│   ├── signal_taxonomy.md        # signal types, base scores, decay
│   └── quotas.md                 # verified free-tier limits with dates
├── src/radar/
│   ├── config.py                 # settings from env
│   ├── db/                       # models, session, repositories
│   ├── ingest/                   # filing discovery, download, hashing
│   ├── parse/                    # PDF → pages → candidate pages
│   ├── extract/                  # LLM extraction, prompts, schemas
│   ├── eval/                     # eval harness, accuracy metrics
│   ├── scoring/                  # fit, timing, priority (pure functions)
│   ├── signals/                  # news, jobs, esg_diff, classify, dedupe
│   ├── briefs/                   # brief + draft generation, validators
│   ├── crm/                      # HubSpot client and sync
│   ├── llm/                      # provider wrapper, cache, rate limiter
│   └── cli.py                    # Typer entrypoint
├── dashboard/                    # Streamlit app (or Next.js app)
├── prompts/                      # versioned prompt files (v1, v2...)
└── tests/
    ├── unit/
    ├── integration/
    └── fixtures/                 # small sample PDFs and mock API payloads
```

---

## 5. Environment variables (`.env.example`)

```
DATABASE_URL=postgresql+psycopg://radar:radar@localhost:5432/radar
LLM_PROVIDER=gemini            # gemini | groq | ollama
GEMINI_API_KEY=
GROQ_API_KEY=
OLLAMA_BASE_URL=http://localhost:11434
LLM_MODEL=
HUBSPOT_PRIVATE_APP_TOKEN=
ADZUNA_APP_ID=
ADZUNA_APP_KEY=
USER_AGENT=FacilioAccountRadar/0.1 (contact: your-email@example.com)
LOG_LEVEL=INFO
```

---

## 6. Database schema

Existing tables that stay as they are: `signals`, `drafts`, `workflow_runs`, `api_usage`. New and changed tables below. Use Alembic for all changes.

### 6.1 Core account tables

```sql
-- companies: one row per listed company (the account)
companies (
  id              BIGSERIAL PRIMARY KEY,
  name            TEXT NOT NULL,
  ticker          TEXT,
  isin            TEXT UNIQUE,
  sector          TEXT,              -- normalized sector label
  hq_city         TEXT,
  hq_state        TEXT,
  website         TEXT,
  esg_page_url    TEXT,              -- page watched for diffs
  hubspot_company_id TEXT,
  in_top25        BOOLEAN DEFAULT FALSE,
  created_at      TIMESTAMPTZ DEFAULT now()
);

-- filings: one row per source document
filings (
  id              BIGSERIAL PRIMARY KEY,
  company_id      BIGINT REFERENCES companies(id),
  fiscal_year     TEXT NOT NULL,     -- e.g. 'FY2024-25'
  doc_type        TEXT NOT NULL,     -- 'BRSR' | 'ANNUAL_REPORT' | 'SUSTAINABILITY_REPORT'
  source_url      TEXT NOT NULL,
  file_path       TEXT NOT NULL,
  file_hash       TEXT NOT NULL,     -- sha256; used for caching and dedupe
  page_count      INT,
  has_text_layer  BOOLEAN,
  downloaded_at   TIMESTAMPTZ DEFAULT now(),
  UNIQUE (company_id, fiscal_year, doc_type, file_hash)
);

-- extracted_fields: every fact, with evidence
extracted_fields (
  id              BIGSERIAL PRIMARY KEY,
  filing_id       BIGINT REFERENCES filings(id),
  field_name      TEXT NOT NULL,     -- see section 7.3
  value           TEXT,              -- raw value as string; NULL if not found
  value_numeric   NUMERIC,           -- normalized numeric where applicable
  unit            TEXT,              -- normalized unit
  status          TEXT NOT NULL,     -- 'found' | 'not_disclosed' | 'not_found' | 'ambiguous'
  page            INT,               -- 1-based PDF page
  quote           TEXT,              -- verbatim supporting text (<= 300 chars)
  confidence      NUMERIC,           -- 0..1 from the model; informational only
  prompt_version  TEXT NOT NULL,
  model           TEXT NOT NULL,
  validated       BOOLEAN DEFAULT FALSE,  -- true if rule checks passed (section 7.5)
  validation_notes TEXT,
  extracted_at    TIMESTAMPTZ DEFAULT now(),
  UNIQUE (filing_id, field_name, prompt_version)
);
```

### 6.2 Scoring and signals

```sql
fit_scores (
  id            BIGSERIAL PRIMARY KEY,
  company_id    BIGINT REFERENCES companies(id),
  filing_id     BIGINT REFERENCES filings(id),
  fit_score     INT NOT NULL,        -- 0..100
  tier          TEXT NOT NULL,       -- 'A' | 'B' | 'C'
  breakdown     JSONB NOT NULL,      -- per-factor points + inputs + evidence ids
  reason        TEXT NOT NULL,       -- human-readable string (section 9.4)
  scoring_version TEXT NOT NULL,
  computed_at   TIMESTAMPTZ DEFAULT now()
);

-- signals table (existing) must support at least:
signals (
  id            BIGSERIAL PRIMARY KEY,
  company_id    BIGINT REFERENCES companies(id),
  signal_type   TEXT NOT NULL,       -- see docs/signal_taxonomy.md
  title         TEXT,
  url           TEXT,
  source        TEXT,                -- 'google_news' | 'adzuna' | 'esg_diff'
  published_at  TIMESTAMPTZ,
  detected_at   TIMESTAMPTZ DEFAULT now(),
  llm_confidence NUMERIC,
  summary       TEXT,
  dedupe_key    TEXT NOT NULL UNIQUE,
  timing_score  INT                  -- computed, 0..100, refreshed on read
);

priority_scores (
  id            BIGSERIAL PRIMARY KEY,
  company_id    BIGINT REFERENCES companies(id),
  fit_score_id  BIGINT REFERENCES fit_scores(id),
  timing_score  INT,
  priority      TEXT NOT NULL,       -- 'act_now' | 'nurture' | 'ignore'
  top_signal_id BIGINT REFERENCES signals(id),
  computed_at   TIMESTAMPTZ DEFAULT now()
);
```

### 6.3 Briefs, drafts, evaluation

```sql
briefs (
  id            BIGSERIAL PRIMARY KEY,
  company_id    BIGINT REFERENCES companies(id),
  signal_id     BIGINT REFERENCES signals(id),
  snapshot      JSONB,               -- sector, facilities, energy, certs, each with evidence ref
  pain_points   JSONB,               -- list of {text, evidence_field_ids}
  matched_modules JSONB,             -- names ONLY from facilio_value_props.md
  opening_line  TEXT,
  discovery_questions JSONB,         -- 3-4 questions
  case_study    JSONB,               -- NULL unless a real public source exists
  evidence_refs JSONB,               -- all extracted_fields ids used
  validation_status TEXT,            -- 'passed' | 'failed'
  validation_errors JSONB,
  created_at    TIMESTAMPTZ DEFAULT now()
);

drafts (  -- existing table; ensure these columns exist
  id            BIGSERIAL PRIMARY KEY,
  brief_id      BIGINT REFERENCES briefs(id),
  subject       TEXT,
  body          TEXT,               -- < 100 words
  word_count    INT,
  status        TEXT DEFAULT 'pending_review',  -- pending_review | approved | rejected
  reviewer_note TEXT,
  hubspot_task_id TEXT,
  created_at    TIMESTAMPTZ DEFAULT now(),
  reviewed_at   TIMESTAMPTZ
);

eval_labels (
  id            BIGSERIAL PRIMARY KEY,
  filing_id     BIGINT REFERENCES filings(id),
  field_name    TEXT NOT NULL,
  true_value    TEXT,
  true_numeric  NUMERIC,
  true_status   TEXT NOT NULL,      -- found | not_disclosed
  true_page     INT,
  labelled_by   TEXT,
  labelled_at   TIMESTAMPTZ DEFAULT now(),
  UNIQUE (filing_id, field_name)
);

-- accuracy view: per-field accuracy over labelled filings
CREATE VIEW eval_accuracy AS ...;  -- compares extracted_fields to eval_labels, by field_name and prompt_version
```

`workflow_runs` and `api_usage` log every pipeline stage and every external API call (provider, tokens/requests, status) so quota use is always visible.

---

## 7. Layer 1 — FIT: ingestion, parsing, extraction

### 7.1 Company universe and filing ingestion

- Target set: **100 listed Indian companies that file BRSR** (replaces any earlier hand-picked list of 50; keep one list only).
- Select across sectors relevant to Facilio (REITs/real estate, IT/ITES campuses, manufacturing, healthcare, retail, hospitality, BFSI with large branch networks, etc.). Record the selection logic in `docs/universe.md`.
- Source filings from public sources: exchange filing portals (BSE/NSE), company investor-relations pages. Respect `robots.txt`; throttle requests; set `USER_AGENT`.
- Command: `radar ingest filings --list data/universe.csv` downloads PDFs, computes sha256, writes `filings` rows, and skips files whose hash is already stored.
- Prefer the most recent fiscal year BRSR. Store the FY explicitly.

### 7.2 Parsing

1. Extract text per page with PyMuPDF; cache to `data/text_cache/{filing_id}/page_{n}.txt`.
2. Detect pages with no or tiny text layer. Run Tesseract OCR on those pages only and flag `ocr=true` in the cache metadata.
3. Extract tables with pdfplumber for pages that look tabular (BRSR Section C indicator tables).
4. **Candidate page selection:** before any LLM call, score pages by keywords per field (for example "energy consumption", "GJ", "renewable", "ISO 14001", "plants", "offices", "water withdrawal", "waste generated", "assurance"). Send the LLM only the top candidate pages (with 1 page of context on each side) for each field group. This is the main token-saving measure.
5. Preserve page numbers exactly as the PDF page index (1-based) and, where visible, the printed page number as a secondary reference.

### 7.3 Fields to extract

Defined precisely in `docs/field_definitions.md`. Minimum set:

| Field | Type / unit | Meaning |
|---|---|---|
| `sector` | text | Industry classification as stated or inferred from the filing's business description (flag if inferred) |
| `facility_count_total` | integer | Total plants + offices (BRSR "locations" disclosure). Also store `plants` and `offices` separately |
| `facility_count_plants` | integer | Number of plants/manufacturing locations |
| `facility_count_offices` | integer | Number of offices |
| `states_countries_of_operation` | text/list | Geographic footprint |
| `total_energy_consumption` | numeric, normalized to GJ (and GWh in display) | Total energy consumed in the FY |
| `renewable_energy_consumption` | numeric, GJ | Energy from renewable sources |
| `renewable_share_pct` | numeric, % | Derived in code from the two above, never by the LLM |
| `energy_intensity` | numeric + unit | As disclosed (per turnover, per sq ft, etc.) |
| `scope1_emissions`, `scope2_emissions` | numeric, tCO2e | If disclosed |
| `water_withdrawal` | numeric, kL | Total withdrawal |
| `waste_generated` | numeric, metric tonnes | Total waste |
| `iso_14001` | boolean / text | Any facility certified to ISO 14001 (mentioned in filing) |
| `iso_45001`, `iso_50001` | boolean / text | If mentioned |
| `green_building_certification` | text | LEED / IGBC / GRIHA etc., as mentioned |
| `sustainability_targets` | text | Stated net-zero / renewable / water / waste targets with dates |
| `assurance_status` | text | BRSR Core reasonable assurance provider and scope, if any |
| `data_collection_notes` | text | Any statement indicating manual or incomplete data compilation (use only if explicitly stated) |

Statuses: `found`, `not_disclosed` (document explicitly says not applicable or not disclosed), `not_found` (searched candidate pages, nothing), `ambiguous` (conflicting values).

### 7.4 Extraction prompt rules

- Prompts live in `prompts/` as versioned files (`extract_energy_v1.md`, etc.). Never edit a prompt in place after an eval run; create a new version and record `prompt_version` on every row.
- Instruct the model: answer only from the supplied page text; return JSON matching the Pydantic schema; include `page`, `quote` (verbatim, max 300 chars), `unit` as written, and `status`; return `not_found` rather than guessing; never calculate or estimate.
- Temperature 0. One field-group per call (energy group, facilities group, certifications group, targets/assurance group) to keep context small and answers focused.
- Unit normalization (kWh/MWh/GWh/GJ/TJ → GJ) is done **in code** after extraction, with unit tests.
- All responses cached by `(file_hash, field_group, prompt_version, model)`.

### 7.5 Validation rules (run after extraction, set `validated`)

- The `quote` must appear in the cached text of the stated `page` (normalized for whitespace). If not, mark `validated=false` and note "quote not found on page".
- Numeric value must appear in the quote.
- Range sanity checks (for example `renewable_energy_consumption <= total_energy_consumption`; facility counts are non-negative integers; units recognized).
- Cross-field checks (plants + offices vs total).
- Unvalidated fields are shown with a warning in the dashboard and are down-weighted or excluded from scoring (see section 9).

### 7.6 Extraction evaluation

- **Hand-label 10 filings** (varied sectors and PDF quality, including at least 2 messy/scanned ones). One JSON per filing in `data/eval/labels/`, loaded into `eval_labels`.
- Write a labelling guide in `data/eval/README.md` so labels are consistent.
- `radar eval run --prompt-version vN` compares extraction to labels:
  - Value match: numeric within tolerance (default 1%) after unit normalization; exact for booleans/text categories.
  - Page match: extracted page equals labelled page (or within the same table spread).
  - Status match: found/not_disclosed agreement.
- Report **per field** accuracy, plus value-accuracy vs page-accuracy, and list every miss with a reason category (OCR error, table split across pages, wrong year, unit error, hallucination, not found).
- Targets are goals, not guarantees; report actual numbers honestly. Example format for README: "92% on energy, 78% on facility count, and why".
- Iterate on prompts and page selection until accuracy is defensible. Keep a changelog in `docs/eval_log.md` (prompt version, model, per-field accuracy, notes).

---

## 8. LLM wrapper (`src/radar/llm`)

- Single interface: `generate_json(prompt, schema, *, model, temperature=0) -> BaseModel`.
- Providers: Gemini, Groq, Ollama. Selected by `LLM_PROVIDER`.
- Features: on-disk/DB cache keyed by input hash; retry with backoff on 429/5xx; hard per-day request ceiling read from `docs/quotas.md`/config; logs every call to `api_usage`; Pydantic validation with up to 2 repair retries.
- If the daily quota is hit, the run stops cleanly, records progress, and resumes next run. It never falls back to a paid provider.
- Use a local Ollama model for prompt iteration; use the free API for final evaluation runs, and record which model produced which numbers.

---

## 9. Scoring (rules-based, `src/radar/scoring`)

All scoring functions are **pure** (inputs in, outputs out), versioned (`scoring_version`) and unit-tested. No LLM calls in this package.

### 9.1 Fit score (0–100)

Starting weights (tune in `docs/scoring.md` with rationale; change only with a new `scoring_version`):

| Factor | Max points | Logic |
|---|---|---|
| Sector match | 15 | Sector in Facilio's target list (from `docs/scoring.md`) |
| Facility count | 20 | Banded: more facilities = more points (for example 1–5, 6–20, 21–50, 51+) |
| Energy consumption | 20 | Banded by total energy (GJ); higher usage = more points |
| Certification gap | 15 | Many facilities with no ISO 14001/50001 or green-building certification = more points (gap = need) |
| Renewable gap | 5 | Low renewable share raises energy-management need |
| Sustainability targets | 5 | Stated targets with dates imply need for tracking/reporting |
| Geography | 5 | Operations in Facilio's served regions |
| Data completeness | 15 | Share of key fields that are `found` and `validated`; penalizes thin evidence |

- A field that is missing contributes 0 for its factor and is listed in the reason as "not found". It is never guessed.
- Unvalidated fields count at reduced weight (default 50%) and are flagged.
- Tiers: A = 75+, B = 50–74, C = below 50 (adjust and document).
- Store the full `breakdown` JSON: factor, inputs, points, evidence field ids.

### 9.2 Pain-point mapping (gap → need)

Used for briefs, not for numeric scoring beyond the factors above:

- High energy use + low/no renewable share → energy management and monitoring.
- Many facilities + no ISO 14001 / LEED / IGBC → standardized maintenance and compliance tracking.
- Water/waste data that appears manually compiled (only if the filing states it) → automated operational data collection.
- Assurance requirement or BRSR Core assurance → auditable operational data trail.

Which **Facilio modules** correspond to each need is defined only in `docs/facilio_value_props.md`.

### 9.3 Timing score (0–100)

- Base score per signal type from `docs/signal_taxonomy.md`. Starting suggestion: ESG/sustainability report released 80; new campus/facility launch or expansion 90; facility-management or energy-manager hiring 70; sustainability/energy certification news 60; generic mention 20.
- Multiply by LLM classification confidence (bounded 0–1) and by a freshness decay, for example exponential with a half-life of 21 days (configurable), floor at 0 after 90 days.
- Multiple signals: take the max, plus a small bonus (capped) for corroborating distinct signal types.
- Timing is recomputed on read so stale signals fade without rewriting rows.

### 9.4 Priority (Fit gated by Timing)

| Fit | Timing | Result |
|---|---|---|
| High (tier A, or B above a threshold) | Live signal (timing ≥ threshold, default 50) | `act_now` → create HubSpot task + brief + draft |
| High | No live signal | `nurture` (no task, no draft) |
| Low | Any | `ignore` |

Thresholds are constants in `scoring/config.py` and covered by tests.

### 9.5 Reason string

Every score has a single readable line with evidence pointers, for example:
`Score 84: REIT, 62 facilities (p.12), 41 GWh energy (p.47), no ISO 14001 found; renewable share not disclosed.`
Rules: cite page numbers, state missing data explicitly, never include a number that is not backed by an `extracted_fields` row.

---

## 10. Layer 2 — TIMING: signal watcher

Run **only for the top 25 accounts** to stay within free quotas. Order of implementation: news → ESG page diff → jobs.

### 10.1 News (Google News RSS)

- Query per company: company name plus keywords (campus, facility, expansion, sustainability report, ESG, net zero, energy, plant).
- Fetch with `feedparser`; store title, URL, published date.
- Dedupe: `dedupe_key = hash(company_id + normalized_title)` plus URL canonicalization; drop near-duplicate titles within a short window.

### 10.2 ESG page diff

- For each top-25 company, fetch `esg_page_url` (and the IR reports page if present), extract main text, hash it, and compare with the previous snapshot.
- On change, compute a text diff and have the LLM classify whether the change is meaningful (new report, new target, new facility) or noise (layout, dates).
- Check `robots.txt` before fetching; throttle; store snapshots in the DB.

### 10.3 Jobs (Adzuna)

- Search for facility manager, plant maintenance, energy manager, sustainability manager roles by company name in India.
- Count and classify; a cluster of such openings is a stronger signal than a single posting.
- Respect Adzuna free-tier call limits; cache results per day.

### 10.4 Classification

- LLM classifies each raw item into a signal type from the taxonomy, with a confidence and a one-sentence summary. Output is schema-validated.
- Items classified as irrelevant are stored with `signal_type='irrelevant'` for dedupe but never trigger action.
- Classification never touches scores directly; scoring code reads `signal_type` and `llm_confidence`.

---

## 11. Layer 3 — ACTION: briefs, drafts, HubSpot

### 11.1 Sales brief (generated for `act_now` accounts)

Sections, in this order:

1. **Snapshot** — sector, facility count, energy profile, certifications; each item with its source page.
2. **Likely pain points** — tied to disclosed gaps (section 9.2), each linked to evidence ids.
3. **Fitting Facilio modules** — selected only from `docs/facilio_value_props.md`.
4. **Opening line** — references the account's own filing numbers or the live signal.
5. **Three or four discovery questions.**
6. **Relevant case study** — only if a real public, cited one exists; otherwise the section is omitted.

Generation approach: Python assembles a structured context (facts + evidence ids + allowed modules + signal); the LLM writes the prose from that context only.

### 11.2 Brief and draft validation (must pass before saving as reviewable)

- Every number in the text must match an `extracted_fields` value in the evidence refs.
- Every module name must be in the approved list.
- No placeholder text, no invented company facts, no unsourced claims.
- Draft: under 100 words (target about 90), plain tone, one clear ask, references one real data point from the filing or the live signal, no exaggerated claims, no recipient email guessing.
- If validation fails, regenerate up to 2 times, then mark `validation_status='failed'` and surface to the user instead of saving silently.

### 11.3 Draft email

- Stored in `drafts` with status `pending_review`.
- The reviewer can edit, approve or reject in the dashboard (or via HubSpot task notes). Nothing is sent by this system.

### 11.4 HubSpot sync (free CRM)

- Authenticate with a private-app token. Required scopes: companies, tasks, notes (read/write as needed).
- Create custom company properties (check free-plan limits first): `radar_fit_score`, `radar_tier`, `radar_reason`, `radar_priority`, `radar_last_trigger`, `radar_last_trigger_date`, `radar_brief_url`.
- Sync steps: match or create company by domain/name → update properties → for `act_now`, create a task ("Reach out: {company} — {signal}") with the brief summary and draft in the task body or a note → store `hubspot_task_id`.
- Idempotent: re-running must not create duplicate tasks (check by company + signal id).
- Rate-limit aware with retries; log to `api_usage`.
- Never create or modify contacts' emails; use only existing contacts.

---

## 12. Dashboard

Pages:

1. **Funnel:** accounts → scored → signalled → task created → draft approved (counts and conversion), so marketing and sales can see what works.
2. **Ranked accounts:** top 25 table with fit score, tier, priority, last signal, filters by sector and tier.
3. **Account detail with evidence drill-down:** click a score to see the breakdown; click any field to see the source page number, the verbatim quote, the confidence, and whether it passed validation (and, if possible, the rendered PDF page image).
4. **Signals feed:** recent signals with type, age-decayed timing score and link.
5. **Briefs and drafts:** view brief, edit draft, approve/reject, link to the HubSpot task.
6. **Extraction quality:** per-field accuracy from `eval_accuracy`, prompt versions compared.

Requirements: read-only except for draft review actions; show "not found" explicitly; no hidden scores.

---

## 13. CLI commands (`radar`)

```
radar db upgrade                      # run migrations
radar ingest filings --list FILE      # download + hash filings
radar parse --filing-id N | --all     # text/OCR/table cache
radar extract --filing-id N | --all --prompt-version vN
radar validate --all
radar eval label-import               # load hand labels
radar eval run --prompt-version vN    # per-field accuracy report
radar score fit --all                 # compute fit scores
radar signals run --top25             # news, esg-diff, jobs
radar score priority --all            # fit gated by timing
radar brief generate --company-id N
radar draft generate --brief-id N
radar sync hubspot --all
radar report funnel
```

Every command is idempotent, logs to `workflow_runs`, supports `--dry-run`, and prints a short summary (counts, quota used).

---

## 14. Testing and quality

- **Unit tests (required):** unit normalization, quote-on-page validation, range checks, every scoring function and band, timing decay, priority matrix, dedupe key, draft word-count and number-matching validators.
- **Integration tests:** parse a small fixture PDF, run extraction with a mocked LLM, write to a test Postgres, score, generate a brief; HubSpot calls mocked.
- **Golden tests:** fixed sample inputs produce fixed reason strings.
- CI runs ruff, black --check, and pytest on every push. Coverage target for `scoring/` and `briefs/validation`: 90%+.
- Never merge changes to prompts or scoring without re-running the eval or scoring tests and logging the result.

---

## 15. Build order (8 weeks)

| Weeks | Focus | Done when |
|---|---|---|
| 1 | Docker (Postgres, optional n8n), schema + migrations, HubSpot custom properties, `facilio_value_props.md` draft, download 100 filings | `radar ingest` stores 100 hashed filings |
| 2–3 | PDF parsing, OCR fallback, candidate page selection, extraction prompts, hand-label 10 filings | Extraction runs end to end on all 10 labelled filings |
| 4 | Eval harness, prompt tuning, per-field accuracy log | Accuracy reported per field and reproducible |
| 5 | Scoring model + tests, HubSpot sync of scores | Top 25 ranked, scores visible in HubSpot |
| 6 | Signal watcher: news, then ESG diff, then jobs | Signals flowing for top 25 with dedupe and decay |
| 7 | Briefs, drafts, validation rules, review flow | 10 briefs + 10 drafts passing validation |
| 8 | Dashboard with evidence drill-down, README, demo video | Live demo path works end to end |

Scope guardrails:
- Run signals on the top 25 only.
- Expect messy PDFs (scans, split tables, inconsistent layouts); the accuracy work lives here, so do not cut Weeks 2–4.
- If time runs short, cut: Adzuna jobs signal, n8n, Next.js (use Streamlit). Do not cut: evidence/page citations, eval harness, validation, human review.

---

## 16. The demo (what everything is built toward)

1. Open the dashboard on a real listed company and click its score.
2. Show the BRSR page, quote and number the facility count came from.
3. Show a new ESG-report signal arriving for that company.
4. Show the HubSpot task created, with the brief and a ~90-word draft that cites the company's own numbers.
5. Show the per-field accuracy table.

---

## 17. Conventions for working in this repo

- Small, focused commits with clear messages; one concern per commit.
- Type hints on public functions; docstrings state inputs, outputs and failure behavior.
- Prefer pure functions and explicit data classes; keep I/O at the edges.
- No new dependency without checking that it is free, maintained and necessary.
- Log, don't print. Never log secrets or full filings.
- When data is missing or ambiguous, surface it; do not paper over it.
- Update the relevant `docs/*.md` file in the same change as any change to fields, weights, signal types or prompts.
- If unsure whether something violates section 2, stop and ask.

---

## 18. Open items for the owner to supply

- Approved `docs/facilio_value_props.md` (module names and claims copied from Facilio's public site, with URLs).
- Final target-sector list and fit weights (confirm or replace the starting weights in section 9.1).
- The 100-company universe file (`data/universe.csv`) or the selection criteria.
- Which dashboard framework (Streamlit or Next.js).
- Verified free-tier limits recorded in `docs/quotas.md`.
