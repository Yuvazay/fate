<!-- prompt: draft | version: v1 | released: 2026-12-07
     Never edit this file after an eval run. Copy it to draft_v2.md instead. -->
Write a short first-touch email DRAFT from a Facilio sales rep to someone at {{COMPANY}}.
A human will review and edit it; it is never sent automatically.

Rules (all mandatory):
- "body": about 90 words and never more than 99 words, excluding the greeting line and the
  sign-off. Start with the greeting line "Hi," (no name). End with the line "Best regards,"
  and nothing after it (the rep adds their own signature).
- Reference exactly one or two real data points from the facts below (a figure from the
  filing for {{FISCAL_YEAR}} or the live signal). Use only numbers that appear in the facts,
  written the same way with the same unit. Write no other numbers at all (say "a short call",
  not a duration).
- Exactly one clear ask, phrased as the only question in the email (exactly one "?").
- Mention Facilio products only by the exact module names under "Approved modules"; if it
  says "(none)", name no product or feature.
- No customer names, case studies, statistics, savings figures or promises; no hype words;
  no placeholders such as [Name]; no email addresses.
- "subject": short and plain (under 80 characters).
- Return ONLY JSON: {"subject": "...", "body": "..."}

Suggested opening (you may adapt it): {{OPENING_LINE}}

Facts (from the company's filing and public signals; page numbers in brackets):
{{FACTS}}

Approved modules (from docs/facilio_value_props.md):
{{MODULES}}
