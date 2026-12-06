# Labelling guide (10 hand-labelled filings)

Goal: a fixed gold set to measure extraction accuracy per field (CLAUDE.md 7.6). Pick 10
filings across sectors and PDF quality, **including at least 2 messy or scanned ones**.

## One JSON file per filing: `data/eval/labels/<isin>_<FY>.json`
```json
{
  "file_hash": "<sha256 of the PDF, from the filings table>",
  "labelled_by": "<your initials>",
  "fields": {
    "total_energy_consumption": {"status": "found", "value": "1,47,600", "unit": "GJ",
                                 "page": 47, "pages": [47, 48],
                                 "prev_year_value": "1,20,000"},
    "iso_50001": {"status": "not_disclosed"}
  },
  "miss_reason_overrides": {}
}
```

## Rules
1. Label **every** field in `docs/field_definitions.md`, using the same definitions.
2. `status`: `found` or `not_disclosed`. Use `not_disclosed` when the document says not
   applicable / not disclosed **or** when the value simply is not in the document.
3. `value`: copy exactly as printed (keep commas; "Nil" stays "Nil"). `unit`: as printed in the
   row or column header. Do not convert.
4. `page`: the 1-based **PDF page index** (what a PDF viewer shows as page n of N), not the
   printed page number. If a table spans two pages, list both in `pages`.
5. Current financial year only. Put the previous-year value in `prev_year_value` when the
   table shows it (lets the harness detect `wrong_year`).
6. Facility counts: label the National and International row totals; label
   `facility_count_total` only if an overall total is printed.
7. Booleans (`iso_*`): "Yes" if the filing states certification, "No" if it states there is
   none, otherwise `not_disclosed`.
8. If an eval run shows the label itself was wrong, fix it here and record
   `"miss_reason_overrides": {"<field>": "label_error"}` for that run's log entry.

Get the hash: `radar` stores it in `filings.file_hash`, or run
`python -c "import hashlib,sys;print(hashlib.sha256(open(sys.argv[1],'rb').read()).hexdigest())" <pdf>`.

Then: `radar eval label-import` and `radar eval run --prompt-version v1`.
