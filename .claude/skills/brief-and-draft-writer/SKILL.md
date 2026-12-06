---
name: brief-and-draft-writer
description: Use when generating or changing account briefs and outreach email drafts, or the prompts and validators that produce them.
---

# Brief and draft writer

## Hard rules
1. **Allowed modules only.** Product modules, capabilities and value props may come **only** from `facilio_value_props.md`. Never name a feature, integration or outcome that is not in that file.
2. **No fabricated case studies, customers, quotes or statistics.** Reference a customer story only if it is in `facilio_value_props.md`, word for word.
3. **Drafts are under 100 words** (the body, not counting the greeting and sign-off). Validation rejects longer drafts.
4. **Number matching.** Every number in a brief or draft must match a stored extracted field or signal for that account, unit included. The validator pulls each number out of the text and checks it against the source data; any number without a match fails the draft.
5. Cite the source of each account fact in the brief (filing and page, or signal URL) so a rep can check it.
6. Drafts are never sent automatically. They are written as drafts or HubSpot tasks for a human to review.

## Validation pipeline
generate → schema check → word count → module allow-list → number matching → save.
On failure, regenerate once with the error message; if it fails again, save nothing and log why.
