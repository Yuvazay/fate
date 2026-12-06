# Free-tier quotas (verified limits only)

CLAUDE.md 3: quotas change, so every limit the pipeline depends on must be checked against the
provider's current documentation and recorded here **with the date checked**. Nothing below
has been verified yet — the table is intentionally empty.

The code never assumes a limit. Each metered API refuses to run until its ceiling is set in
`.env` (`LLM_DAILY_REQUEST_LIMIT`, `ADZUNA_DAILY_REQUEST_LIMIT`,
`HUBSPOT_DAILY_REQUEST_LIMIT`). Set each one at or below the verified limit. When a ceiling
is reached the run stops cleanly, keeps its progress and resumes next run; it never switches
to a paid plan or key. Local Ollama is unmetered. Usage: the `api_usage` table, and the
"quota used today" line every `radar` command prints (counted per UTC day).

| Service | Plan | Limit that matters | Verified value | Source URL | Date checked | Ceiling set in .env |
|---|---|---|---|---|---|---|
| Gemini API | free tier | requests/day and /minute for the chosen model | _not verified_ | | | |
| Groq | free tier | requests/day, tokens/minute for the chosen model | _not verified_ | | | |
| Adzuna | free | API calls/day (and /month) | _not verified_ | | | |
| HubSpot | free CRM, private app | API calls per 10 s and per day; custom company properties | _not verified_ | | | |
| Vercel (only if Next.js is chosen) | hobby | — | _not verified_ | | | |
