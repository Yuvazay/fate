"""eval_accuracy view: per-field accuracy of extracted_fields against eval_labels

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-07

Rules (mirrors radar.eval.compare, which is the authoritative report):
- One row per (prompt_version, field_name). Every label is counted for every prompt version
  that exists, so a field the extractor never produced counts as a miss, not as "absent".
- status_accuracy: label "found" vs extracted "found" agree (not_disclosed/not_found/ambiguous
  are all "no value").
- value_accuracy: numeric labels only, within 1% relative tolerance after normalization.
  Text/boolean value accuracy is reported by `radar eval run`, not by this view.
- page_accuracy: labelled "found" rows with a page; the extracted page must equal the
  labelled page or be in the labelled table spread (true_pages).
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

VIEW_SQL = """
CREATE VIEW eval_accuracy AS
WITH versions AS (
    SELECT DISTINCT prompt_version FROM extracted_fields
)
SELECT
    v.prompt_version,
    el.field_name,
    COUNT(*) AS n_labels,
    AVG(
        CASE WHEN (el.true_status = 'found') = (COALESCE(ef.status, 'not_found') = 'found')
             THEN 1.0 ELSE 0.0 END
    ) AS status_accuracy,
    AVG(
        CASE WHEN el.true_status = 'found' AND el.true_numeric IS NOT NULL THEN
            CASE WHEN ef.value_numeric IS NOT NULL
                      AND ABS(ef.value_numeric - el.true_numeric) <= 0.01 * ABS(el.true_numeric)
                 THEN 1.0 ELSE 0.0 END
        END
    ) AS value_accuracy,
    AVG(
        CASE WHEN el.true_status = 'found' AND el.true_page IS NOT NULL THEN
            CASE WHEN ef.page IS NOT NULL
                      AND (ef.page = el.true_page
                           OR COALESCE(el.true_pages, '[]'::jsonb) @> to_jsonb(ef.page))
                 THEN 1.0 ELSE 0.0 END
        END
    ) AS page_accuracy
FROM eval_labels el
CROSS JOIN versions v
LEFT JOIN extracted_fields ef
       ON ef.filing_id = el.filing_id
      AND ef.field_name = el.field_name
      AND ef.prompt_version = v.prompt_version
GROUP BY v.prompt_version, el.field_name
"""


def upgrade() -> None:
    op.execute(VIEW_SQL)


def downgrade() -> None:
    op.execute("DROP VIEW IF EXISTS eval_accuracy")
