# Schema notes (differences from CLAUDE.md section 6)

Migrations: `alembic/versions/0001_initial_schema.py` (tables) and
`0002_eval_accuracy_view.py` (the `eval_accuracy` view). The repository started empty, so the
"existing" tables (`signals`, `drafts`, `workflow_runs`, `api_usage`) are created in 0001 with
at least the columns CLAUDE.md requires.

Additions, each needed by a CLAUDE.md requirement:

| Table / column | Why |
|---|---|
| `eval_labels.true_unit`, `true_pages` (JSONB list), `prev_year_value`, `notes` | Unit-aware value match, "within the same table spread" page match, and `wrong_year` miss detection (7.6). |
| `esg_snapshots` (company_id, url, content_hash, text, fetched_at) | "store snapshots in the DB" (10.2). |
| `drafts.validation_status`, `drafts.validation_errors` | A draft that fails validation after 2 regenerations is stored as failed and surfaced (11.2), and is never synced to HubSpot. |
| `workflow_runs.command, status, dry_run, params, summary, error, started_at, finished_at` | Every command logs a run (13). |
| `api_usage.provider, model, endpoint, status, requests, input_tokens, output_tokens` | Quota visibility (6, 8). |
| CHECK constraints on statuses, tiers, priorities, doc types | Reject invalid values at the DB. |

`signals.timing_score` exists as required but is left NULL: timing decays with age and is
recomputed on read (9.3); a stored decayed value would go stale (`signal-classifier` skill).
`priority_scores.timing_score` is a snapshot at computation time, alongside `computed_at`.

`eval_accuracy` scores numeric value accuracy with a 1% tolerance; text/boolean value
accuracy is reported by `radar eval run` only.
