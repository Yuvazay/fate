# Free-tier quotas (verified limits only)

CLAUDE.md 3: quotas change, so every limit the pipeline depends on must be checked against the
provider's current documentation and recorded here **with the date checked**.

The code never assumes a limit. Each metered API refuses to run until its ceiling is set in
`.env` (`LLM_DAILY_REQUEST_LIMIT`, `ADZUNA_DAILY_REQUEST_LIMIT`,
`HUBSPOT_DAILY_REQUEST_LIMIT`). When a ceiling is reached the run stops cleanly, keeps its
progress and resumes next run; it never switches to a paid plan or key. Usage: the
`api_usage` table and the "quota used today" line every `radar` command prints (UTC day).

| Service | Plan | What the docs say (verbatim where quoted) | Source | Checked | Ceiling in .env |
|---|---|---|---|---|---|
| Gemini API | free | Free-tier text models: `gemini-3.8-flash`, `gemini-3.6-flash`, `gemini-3.5-flash-lite`. Per-model RPM/TPM/RPD for these are **not published** on the docs pages; the page says limits "can be viewed in Google AI Studio". "Rate limits are applied per project, not per API key." "Requests per day (RPD) quotas reset at midnight Pacific time." Free tier: "Content used to improve our products." | https://aistudio.google.com/docs/rate-limits, https://aistudio.google.com/docs/pricing | 2026-12-07 | `LLM_MODEL=gemini-3.5-flash-lite` (on 2026-12-07 `gemini-3.6-flash` returned 503 on every try and `gemini-3.8-flash` took 94 s per call), `LLM_DAILY_REQUEST_LIMIT=200`, `LLM_MIN_INTERVAL_SECONDS=6` (≤ 10 requests/minute) — conservative guesses **below** typical free limits; replace with your project's numbers from https://aistudio.google.com/rate-limit |
| HubSpot | free CRM, service key | Service keys are "subject to the same limits as privately distributed apps": Free and Starter "100 / app" per 10 seconds, "250,000 / account" per day; daily limit resets at midnight in the account's time zone. Search endpoints have stricter limits and send no rate-limit headers. Custom-property limit for the free CRM: not stated. | https://developers.hubspot.com/docs/api/usage-details, https://developers.hubspot.com/docs/apps/developer-platform/build-apps/authentication/account-service-keys | 2026-12-07 | `HUBSPOT_DAILY_REQUEST_LIMIT=2000` (the sync needs far fewer) |
| Bing News RSS | free, no key | robots.txt allows `/news/search` for our User-Agent (checked programmatically). No published request limit; we fetch one feed per top-25 company per run, ≥ 3 s apart per host. | https://www.bing.com/robots.txt | 2026-12-07 | — |
| Google News RSS | — | robots.txt: `User-agent: *` `Disallow: /` (only home/topics/stories/publications/about allowed) → **not used**. | https://news.google.com/robots.txt | 2026-12-07 | — |
| GDELT DOC API | free | Robots allows it, but returned HTTP 429 "Please limit requests to one every 5 seconds" on every attempt from this network → not used. | https://api.gdeltproject.org | 2026-12-07 | — |
| Adzuna | free | _not verified_ (no keys yet) | | | `ADZUNA_DAILY_REQUEST_LIMIT=0` (disabled) |

**Data note:** Gemini's free tier uses submitted content to improve Google's products. The
synthetic mock filings contain no real data. BRSR filings are public documents, but keep this
in mind before sending anything that is not public.
