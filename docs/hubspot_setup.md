# HubSpot setup (free CRM)

The sync never creates HubSpot properties from code (`hubspot-sync` skill rule 3), never
creates contacts and never writes email addresses. It matches or creates **companies**,
updates the `radar_*` properties in one batch call, and creates one **task** per
(company, signal) for `act_now` accounts whose brief and draft passed validation.

## 1. Private app
Settings → Integrations → Private Apps → create "Account Radar" with scopes:
`crm.objects.companies.read`, `crm.objects.companies.write`, `crm.schemas.companies.read`
(to check properties), and the tasks/notes object scopes your portal offers for writing tasks.
Put the token in `.env` as `HUBSPOT_PRIVATE_APP_TOKEN` (never commit it). Set
`HUBSPOT_DAILY_REQUEST_LIMIT` from the limit you verified (docs/quotas.md).

## 2. Company properties (create by hand)
Settings → Properties → Company properties → Create, group "Account Radar". Check the free
plan's custom-property limit first.

| Internal name | Type | Field type | Value written |
|---|---|---|---|
| `radar_fit_score` | Number | Number | 0–100 |
| `radar_tier` | Single-line text | Text | A / B / C |
| `radar_reason` | Multi-line text | Textarea | reason string with page cites |
| `radar_priority` | Single-line text | Text | act_now / nurture / ignore |
| `radar_last_trigger` | Single-line text | Text | top signal title |
| `radar_last_trigger_date` | Date | Date picker | YYYY-MM-DD |
| `radar_brief_url` | Single-line text | Text | dashboard link (if `DASHBOARD_BASE_URL` is set) |

Check with: `radar sync hubspot --all --check-properties` (lists any that are missing; the
sync stops if any are missing).

## 3. Idempotency
- Companies: stored `companies.hubspot_company_id`, else search by domain, else by name, else
  create.
- Tasks: subject `Reach out: <company> — <signal> [radar c<company_id>/s<signal_id>]`. Checked
  first against `drafts.hubspot_task_id`, then by an exact subject search in HubSpot, so a
  re-run never creates a duplicate even if the local id was lost.
- 429s back off using `Retry-After`; 5xx back off exponentially; every call is logged to
  `api_usage`.
