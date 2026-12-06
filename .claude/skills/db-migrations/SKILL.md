---
name: db-migrations
description: Use when changing the Postgres schema, SQLAlchemy models, views or JSONB columns, or writing an Alembic migration.
---

# DB migrations

## Workflow
1. Change the SQLAlchemy models.
2. `alembic revision --autogenerate -m "<what changed>"`
3. **Read the generated migration.** Autogenerate misses or garbles renames, enum changes, server defaults, JSONB details and views. Fix them by hand.
4. Write a working `downgrade()`.
5. `alembic upgrade head` on a fresh DB and on a copy with data, then `alembic downgrade -1` and `upgrade head` again.
6. Run `pytest`.

## Hard rules
- **`filings` and `extracted_fields` are never edited by hand.** No manual `UPDATE` or `DELETE`, in a migration or at a psql prompt. Fix bad data by re-running extraction, which writes new rows tagged with `prompt_version`. Schema changes to these tables (new columns, indexes) are fine, and so is a backfill computed from data already there.
- Writes use idempotent upserts (`INSERT ... ON CONFLICT ... DO UPDATE`) on natural keys.
- Views go in migrations (`op.execute`) with both create and drop.
- Never edit a migration that has already been applied anywhere shared. Add a new one.
