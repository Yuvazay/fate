# Signal taxonomy

Each signal has exactly one `signal_type`. The list is fixed in
`src/radar/signals/taxonomy.py`, base scores in `src/radar/scoring/config.py`; a test asserts
they match. Add a type only by updating both, the classifier prompt and the tests together.

| signal_type | Base | Half-life | Assigned by | Meaning |
|---|---|---|---|---|
| `facility_expansion` | 90 | 21 d | LLM | New or expanded campus, plant, office, hospital, hotel, mall or warehouse |
| `esg_report_released` | 80 | 21 d | LLM | New BRSR / sustainability / ESG / integrated report published |
| `hiring_cluster` | 70 | 21 d | rules | ≥ 3 relevant facility/energy/sustainability openings (Adzuna) |
| `certification_news` | 60 | 21 d | LLM | ISO 14001/50001/45001, LEED, IGBC, GRIHA certification news |
| `sustainability_target` | 60 | 21 d | LLM | New net-zero, renewable, water or waste target announced |
| `hiring_single` | 45 | 21 d | rules | 1–2 relevant openings |
| `generic_mention` | 20 | 21 d | LLM | About the company, none of the above |
| `irrelevant` | 0 | — | LLM | Not about the company; stored for dedupe, never triggers action |

- Rule-assigned (jobs) signals carry confidence 1.0: relevance is decided by title rules
  (`signals/jobs.py`), not by the LLM, and an employer-name check guards against name clashes.
- Timing math: see `docs/scoring.md`. Floor: 0 after 90 days.

## Sources (top-25 accounts only)

> **Open decision (found 2026-12-07):** `https://news.google.com/robots.txt` says
> `User-agent: *` / `Disallow: /` and only allows the home, topics, stories, publications and
> about pages. `/rss/search` is therefore disallowed, and hard rule 8 (respect robots.txt) wins
> over the CLAUDE.md 10.1 choice of source. The fetcher checks robots.txt on every run, so the
> news source currently skips every company with "robots.txt disallows ...". The owner needs to
> choose a replacement that allows automated access (for example company IR press-release
> feeds or publisher RSS feeds whose robots.txt permits it), then update this file and
> `signals/news.py` together.

1. **News** — Google News RSS (blocked by robots.txt, see above), query `"<company>" (campus OR facility OR expansion OR
   "sustainability report" OR ESG OR "net zero" OR energy OR plant)`, India edition. At most 10
   newest items per company per run; items older than 90 days are skipped (they would score 0).
2. **ESG page diff** — `companies.esg_page_url`. The first fetch stores a baseline snapshot.
   Later changes are diffed; only meaningful *added* lines are classified (date-only,
   copyright, cookie and number-only lines are noise).
3. **Jobs** — Adzuna India, one cached call per company per day, ceiling from
   `ADZUNA_DAILY_REQUEST_LIMIT`.

## Dedupe keys
- News: `sha256(company_id, normalized_title)` (CLAUDE.md 10.1), plus a canonical-URL check
  (lowercase host, no fragment, no `utm_*`/tracking params, no trailing slash) and a
  near-duplicate title check (≥ 0.9 similarity within 7 days).
- ESG: `sha256(company_id, canonical_url, content_hash)`.
- Jobs: `sha256(company_id, signal_type, ISO week)` — one hiring signal per type per week.
- Inserts are `ON CONFLICT (dedupe_key) DO NOTHING`; re-running never duplicates.

Raw responses are cached under `data/http_cache/{news,esg,adzuna}/<date>/` so classification
can be re-run without re-fetching.
