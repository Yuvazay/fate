---
name: pdf-debugging
description: Use when an extraction from a BRSR PDF is wrong or null and you need to find out why (OCR, split table, wrong year, wrong page).
---

# PDF debugging

Work through these steps in order and stop when you find the cause.

1. **Find the page.** Check which pages page selection sent to the model, and whether the value is on one of them. If not, the cause is `wrong_page`.
2. **Open the cached page text** for that filing and page (the text the model actually saw). It is at `data/text_cache/<filing_id>/page_<n>.txt`, with pdfplumber table text in
`page_<n>.tables.txt` and per-page flags (`ocr`, `ocr_failed`, `tabular`, `printed_page`) in
`meta.json`. Re-parse one filing with `radar parse --filing-id N --force`. The pages sent to
the model for a group are `select_candidate_pages(...)` in `src/radar/parse/candidates.py`.
   - Search for the expected number. If it is missing or garbled, go to step 3.
3. **Check the OCR flag.** Was the page OCR'd (scanned) or does it have a native text layer?
   - Native text with the number missing usually means the table is an image. Re-run with OCR forced (Tesseract via PyMuPDF).
   - OCR'd text with digits garbled (`O`/`0`, `l`/`1`, lost commas) means the cause is `ocr`. Try a higher DPI or a page-specific OCR setting.
4. **Look at the table layout.** Render the page to an image and compare it with the text.
   - Row labels and values separated, columns interleaved, or the table continuing on the next page means `split_table`. Try pdfplumber table extraction or including the next page.
5. **Check the year.** BRSR tables show the current and previous FY. If the value matches the previous-year column, the cause is `wrong_year`.
6. **Check the unit** in the table header or footnote. If the number is right but the unit is wrong, the cause is `unit`.

Record the cause using the categories in the **eval-harness** skill. If the gold label itself is wrong, mark it `label_error`.

Tools: PyMuPDF (`fitz`) for text, rendering and OCR; pdfplumber for table structure. The built-in `pdf` skill is also available.
