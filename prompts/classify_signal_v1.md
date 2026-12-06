<!-- prompt: classify_signal | version: v1 | released: 2026-12-07
     Never edit this file after an eval run. Copy it to classify_signal_v2.md instead. -->
You classify one item (a news headline or a change on a company's ESG web page) about the
Indian listed company "{{COMPANY}}" as a possible buying signal for facility operations,
maintenance and energy-management software.

Choose exactly one signal_type:
- facility_expansion: the company opens, builds or acquires a new campus, plant, office,
  hospital, hotel, mall, warehouse or other facility, or expands an existing one.
- esg_report_released: the company publishes a new BRSR, sustainability, ESG or integrated report.
- certification_news: a facility gets (or targets) ISO 14001 / ISO 50001 / ISO 45001 / LEED /
  IGBC / GRIHA or a similar energy or green-building certification.
- sustainability_target: the company announces a new net-zero, renewable, water or waste target.
- generic_mention: about this company but none of the above (results, stock moves, leadership).
- irrelevant: not about this company (name clash, another firm, a market roundup).

Rules:
- Use only the item text below. Do not use outside knowledge and do not speculate.
- "confidence" is your confidence from 0 to 1 that the type is right.
- "summary" is one plain sentence (max 300 characters) saying what happened, using only facts
  in the item.
- Return ONLY JSON: {"signal_type": "...", "confidence": 0.0, "summary": "..."}

Source: {{SOURCE}}
Title: {{TITLE}}
Text:
{{TEXT}}
