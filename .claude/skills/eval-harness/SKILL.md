---
name: eval-harness
description: Use after any change to extraction prompts, the model, or page selection, or when asked to measure extraction accuracy. Covers running `radar eval run`, reading per-field accuracy, classifying misses, and logging to docs/eval_log.md.
---

# Eval harness

## When to run it
Run it after **any** change to prompts, the model or page selection. Do not report a change as an improvement without eval numbers.

## Run
```
radar eval run
```
Flags:
- `--prompt-version vN` (required): which extraction rows to score.
- `--labels DIR`: label set (default `data/eval/labels`; load it first with
  `radar eval label-import [--labels DIR]`).
- `--field NAME` (repeatable): field subset.
- `--tolerance 0.01`: relative numeric tolerance.
- `--log "<change>" --decision keep|revert|pending`: append the entry below to
  `docs/eval_log.md`. Each run also saves JSON to `data/eval/results/`, and the report shows
  "prev" from the last run on the same label set.
Misses are auto-categorized (marked `(auto)`); override one in the label file with
`"miss_reason_overrides": {"<field>": "<reason>"}`. The `eval_accuracy` view (dashboard) shows
numeric value accuracy only.

## Read the results
- Look at **per-field accuracy**, not just the overall number. A gain in total accuracy can hide a regression in one field.
- Compare against the last entry in `docs/eval_log.md` on the same label set.
- Treat any field that drops by more than a few points as a regression to explain before merging.

## Miss-reason categories
Put every miss into exactly one category:
- `wrong_page`: page selection missed the page that holds the value
- `ocr`: the text layer is wrong or missing (see the **pdf-debugging** skill)
- `split_table`: the table spans pages or columns and the row or column was misread
- `wrong_year`: the previous FY was taken instead of the current one
- `unit`: the right number with the wrong unit or normalization
- `hallucination`: the value or quote is not on the page
- `false_null`: the value was present but null was returned
- `label_error`: the gold label is wrong (fix the label and note it)

## Log it
Append an entry to `docs/eval_log.md`:
```
## YYYY-MM-DD: <short change description>
- prompt_version / model / page-selection version
- label set and N docs
- overall accuracy (prev → now)
- per-field table (prev → now)
- top miss reasons with counts
- decision: keep / revert
```
