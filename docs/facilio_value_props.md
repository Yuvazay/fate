# Facilio value props — APPROVED claims only

This file is the **only** source of Facilio module names, claims and case studies used in
briefs and drafts (CLAUDE.md rules 6 and 7). The brief/draft validators reject any product or
module name that is not listed here.

**Status: NOT APPROVED.** It ships empty on purpose. Until the owner fills it in from Facilio's
public website and sets `approved_by` and `approved_on`, `radar brief generate` and
`radar draft generate` refuse to run.

How to fill it in:
1. For each module, copy the name and claims **from Facilio's public website**, and put the
   page URL in `source`. Do not paraphrase claims into stronger ones.
2. Tag each module with the needs it serves (from CLAUDE.md 9.2):
   `energy_management`, `maintenance_compliance`, `data_collection`, `audit_trail`.
3. Add a case study only if a real, public, citable page exists; put its URL in `url`.
   Modules without a `source` URL and case studies without a `url` are ignored.
4. Fill in `approved_by` and `approved_on` (YYYY-MM-DD) below.

Format (the examples are inside a comment so they are not parsed):

<!--
## Module: <exact module name from facilio.com>
- source: https://facilio.com/<page>
- needs: energy_management, audit_trail
- claim: <claim copied from that page>

## Case study: <title>
- url: https://facilio.com/<case-study-page>
- needs: maintenance_compliance
- text: <one-sentence summary copied from that page>
-->

approved_by:
approved_on:
