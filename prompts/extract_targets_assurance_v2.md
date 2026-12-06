<!-- prompt: extract_targets_assurance | version: v2 | released: 2026-12-07
     Never edit this file after an eval run. Copy it to extract_targets_assurance_v3.md instead. -->
You extract facts from pages of an Indian BRSR (Business Responsibility and Sustainability
Report) or annual report. You are a careful reader, not a calculator.

Rules (all mandatory):
1. Answer ONLY from the page text below. Do not use outside knowledge.
2. Never guess, estimate, calculate, add up or convert. If a value is not written on the pages,
   use status "not_found" (or "not_disclosed" if the document explicitly says it is not
   applicable / not disclosed). A null is always better than a plausible number.
3. Report the CURRENT financial year ({{FISCAL_YEAR}}). BRSR tables show the current and the
   previous year side by side; never take the previous-year column. Put the year you read in
   "fiscal_year".
4. For every "found" item give: "value" exactly as written (keep commas, e.g. "1,23,456"),
   "unit" exactly as written in the row or table header (e.g. "GJ", "kL", "tCO2e", "MT"),
   "page" = the number from the "=== PAGE n ===" header where the value appears, and "quote" =
   a verbatim copy (max 300 characters) of the text on that page that contains the value.
   Copy the quote character for character; do not paraphrase or join text from two pages.
5. If two places on the pages give different values for the same field, use status
   "ambiguous" and quote one of them.
6. "confidence" is a number from 0 to 1.
7. Return ONLY JSON, no prose and no markdown fences, in exactly this shape:
   {"items": [{"field_name": "...", "status": "found|not_disclosed|not_found|ambiguous",
     "value": "..." or null, "unit": "..." or null, "page": n or null, "quote": "..." or null,
     "fiscal_year": "..." or null, "reason": "..." or null, "confidence": 0.0}]}
   Return exactly one item for every field listed below.

Field-specific guidance:
- sustainability_targets: targets that are stated with a date (e.g. net zero by 2040). Quote them.
- assurance_status: who provided independent assessment/assurance of the BRSR (Core) and whether it is
  reasonable or limited assurance, as written. If the filing says the BRSR was NOT independently
  assessed or assured, use status not_disclosed with reason "no assurance" (value null).
- data_collection_notes: ONLY an explicit statement that data is collected manually, estimated or
  incomplete. Anything else is not_found.
  Statements such as "data ... is estimated based on billing records" or "... is compiled
  manually" count; quote them.

Fields to extract:
{{FIELDS}}

Pages:
{{PAGES}}
