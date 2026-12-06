---
name: hubspot-sync
description: Use when touching code that reads from or writes to HubSpot (companies, custom properties, tasks, notes), or the HubSpot private-app setup.
---

# HubSpot sync

## Hard rules
1. **Idempotent.** Re-running sync must never create duplicate tasks or notes. Before creating, look up by a stable key, such as a custom property holding our internal id or a `dedupe_key` written into the task. Update rather than create when it already exists.
2. **No contact email creation.** Do not create contacts or write email addresses into HubSpot. Sync works at the company level, plus tasks and notes.
3. **Only use the defined custom properties.** Do not create new HubSpot properties from code. Add them by hand in HubSpot and list them below.
4. **Free-plan limits.** Batch requests, respect the API rate limits (back off on 429 using `Retry-After`), and keep the number of custom properties and records within the free CRM's limits.
5. Auth uses the private-app token from an environment variable. Never log it or commit it.

## Custom properties
Created by hand (see `docs/hubspot_setup.md`); `radar sync hubspot --check-properties`
verifies them and the sync stops if any is missing:
`radar_fit_score` (number), `radar_tier` (text), `radar_reason` (multi-line text),
`radar_priority` (text), `radar_last_trigger` (text), `radar_last_trigger_date` (date),
`radar_brief_url` (text). Task dedupe key: the subject suffix `[radar c<company>/s<signal>]`,
checked against `drafts.hubspot_task_id` first, then by exact subject search.

## Testing
Mock HubSpot in tests. Never point tests at the real portal.
