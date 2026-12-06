# Company universe

Target: **100 listed Indian companies that file BRSR** (one list only: `data/universe.csv`).
This file records how they were selected. **Owner to supply** (CLAUDE.md 18): the list itself
or the selection criteria.

## Proposed selection logic (to confirm)
1. Start from companies required to file BRSR (top 1,000 listed by market capitalisation).
2. Keep sectors where facility operations and energy are material to Facilio: REITs/real
   estate, IT/ITES campuses, manufacturing, healthcare, retail, hospitality, BFSI with large
   branch networks.
3. Prefer companies with many locations (BRSR Section A "Number of locations").
4. Use the most recent fiscal year's BRSR; record the FY explicitly.

## File format
See `data/universe.example.csv`. Columns: `name, ticker, isin, sector, hq_city, hq_state,
website, esg_page_url, fiscal_year (FY2024-25), doc_type (BRSR | ANNUAL_REPORT |
SUSTAINABILITY_REPORT), filing_url, local_path`.

- `filing_url` is the public page/PDF the filing came from (exchange portal or company IR page).
- Exchange portals often block automated downloads. Do not work around that: download the PDF
  by hand, save it anywhere, and put its path in `local_path`. The ingester copies it into
  `data/filings/` and hashes it; the original is never modified.
- `esg_page_url` is the page the ESG-diff signal watches (top 25 only).
