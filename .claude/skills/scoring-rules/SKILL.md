---
name: scoring-rules
description: Use when changing account scoring logic, weights, thresholds or score bands, or adding a new scoring input.
---

# Scoring rules

## Hard rules
1. **Scoring is a pure function.** Pass in the extracted fields and signals; get back the score, band and breakdown. No DB calls, network, clock reads (pass `now` in) or randomness inside scoring code.
2. **Bump `scoring_version`** on any change to weights, bands, inputs or formula. Stored scores record the version that produced them. Never rewrite old scores in place; re-score them under the new version.
3. **Update `docs/scoring.md`** in the same change: weights table, band cutoffs, the rationale and a changelog line with the new version.
4. **Tests must pass.** Update or add tests for:
   - the boundary values of each band (just below, at and just above each cutoff)
   - missing or null inputs (a score must still compute, and nulls are never treated as zero unless documented)
   - a golden set of known accounts whose bands should not change unexpectedly
5. The score output includes a per-input **breakdown**, so a rep can see why an account scored as it did.

## Checklist
- [ ] Logic changed in the pure scoring module only
- [ ] `scoring_version` bumped
- [ ] `docs/scoring.md` updated
- [ ] `pytest` passes, with new tests for the change
- [ ] Noted how many accounts change band on the current data
