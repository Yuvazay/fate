---
name: signal-classifier
description: Use when adding or changing buying-signal sources (RSS feeds, job boards like Adzuna, web pages watched for changes) or signal types, dedupe logic or decay math.
---

# Signal classifier

## Taxonomy
Each signal has exactly one `signal_type` from a fixed list. Add a new type only by updating the list, the classifier and its tests together.
Defined in `src/radar/signals/taxonomy.py` and `docs/signal_taxonomy.md` (base score, half-life):
`facility_expansion` 90, `esg_report_released` 80, `hiring_cluster` 70 (rules, ≥3 openings),
`certification_news` 60, `sustainability_target` 60, `hiring_single` 45 (rules),
`generic_mention` 20, `irrelevant` 0. Half-life 21 days for all (per-type overrides in
`HALF_LIFE_DAYS`); 0 after 90 days. Note: news.google.com's robots.txt disallows `/rss/search`,
so the Google News source is blocked until a permitted source is chosen.

## Dedupe keys
- Each signal has a deterministic `dedupe_key`, for example `hash(source, normalized_url)` or, for jobs, `hash(source, company_id, normalized_title, location)`.
- Inserts are upserts on `dedupe_key`. Re-running a fetch must never create duplicates.
- Normalize URLs before hashing: drop tracking parameters, the fragment and any trailing slash, and lowercase the host.

## Decay
- A signal's weight decays with age: `weight = base_weight * 0.5 ** (age_days / half_life_days)`, where the half-life is set per `signal_type`.
- Decay is computed at scoring time from `observed_at`. Never store a decayed weight.
- Document half-lives next to the taxonomy and in `docs/scoring.md`.

## Fetching rules
- **Respect robots.txt.** Check it before fetching any page and skip disallowed paths.
- **Throttle.** No more than one request every few seconds per host, and send an honest User-Agent that names the tool, without personal contact details.
- **Quotas.** Track API calls per day (Adzuna has a free-tier quota). Stop cleanly when the quota is reached; do not retry in a loop.
- **Page diffing.** Store the extracted text and compare it with the previous text. Emit a signal only for meaningful added text, not layout or date-only changes.
- Cache raw responses so the classifier can be re-run without re-fetching.
