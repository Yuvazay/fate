# Scoring

All scores are deterministic Python rules in `src/radar/scoring/` (pure functions, no LLM, no
DB, no clock reads). Constants live in `src/radar/scoring/config.py`. Any change to weights,
bands, thresholds, inputs or formula requires a new version string, an update to this file
and the scoring tests (see the `scoring-rules` skill). Old scores are never rewritten.

Current versions: **fit-v1**, **timing-v1**.

> **Decision (2026-12-07, delegated by the owner in chat):** keep the CLAUDE.md 9.1 starting
> weights and the target-sector list below unchanged as `fit-v1`. Revisit after the first real
> eval; any change becomes `fit-v2` with a changelog line here.

## Fit score (0–100)

| Factor | Max | Rule (fit-v1) |
|---|---|---|
| Sector match | 15 | Stated business activity normalized to a sector label; target sectors: real estate/REIT, IT/ITES, manufacturing, healthcare, retail, hospitality, BFSI. If the filing gives no sector, the owner's universe-list sector is used at 50% and labelled "(universe list)". |
| Facility count | 20 | 1–5 → 5, 6–20 → 10, 21–50 → 15, 51+ → 20. Count = stated total, else National + International row totals, else plants + offices (sums done in code, never by the LLM). |
| Energy consumption | 20 | Total energy in GJ: > 0 → 5, ≥ 36,000 GJ (10 GWh) → 10, ≥ 180,000 GJ (50 GWh) → 15, ≥ 720,000 GJ (200 GWh) → 20. |
| Certification gap | 15 | For ISO 14001, ISO 50001 and green-building: gap 1 if searched and not mentioned (`not_found`/`not_disclosed`) or stated "No"; 0 if certified; 0.5 if the deciding row is unvalidated; 0 (unknown) if the row is missing or ambiguous. Points = 15 × average gap × (facility points / 20). |
| Renewable gap | 5 | Renewable share (derived in code) < 10% → 5, < 30% → 3, < 60% → 1, else 0. Missing renewable value → 0 and "not disclosed/not found" (never treated as 0%). |
| Sustainability targets | 5 | Targets found with a year (2020–2099) → 5; found without a date → 2. |
| Geography | 5 | Footprint mentions India or an Indian state/UT → 5. |
| Data completeness | 15 | 15 × (credit / 10) over: sector, facility count (derived counts), total energy, renewable energy, scope 1, scope 2, water, waste, ISO 14001, targets. Credit 1 if found and validated, 0.5 if found but unvalidated. |

- **Unvalidated fields** (failed a section 7.5 check) count at 50% (`UNVALIDATED_WEIGHT`) and
  are flagged `[unvalidated]` in the reason.
- **Missing fields** contribute 0 and are named in the reason ("not found" / "not disclosed").
- Score = round-half-up of the factor sum, clamped to 0–100.
- **Tiers:** A ≥ 75, B 50–74, C < 50.
- `fit_scores.breakdown` stores every factor with inputs, points and evidence field ids.

### Rationale
- Facility count and energy are the two strongest proxies for the size of a facility
  operations / energy management problem, so they carry the most points.
- The certification gap is scaled by facility count: "no ISO 14001" matters more across 60
  sites than across 2.
- Data completeness rewards accounts whose evidence we can actually show a rep; thin
  evidence should not rank high.

### Reason string
`Score 82: Real estate (p.2), 62 facilities (p.2), 41 GWh energy (p.3), no ISO 14001 found,
10% renewable (p.3), dated targets (p.5).` — present facts with pages first, then `;` and the
missing items. Energy is shown in GWh (GJ ÷ 3,600). Golden strings are pinned in
`tests/unit/test_scoring_fit.py`.

## Timing score (0–100)

per signal = base(type) × confidence (clamped 0–1) × 0.5^(age_days / half-life), and 0 once
the signal is older than 90 days. Age is from `published_at`, else `detected_at`; future
timestamps count as age 0. Account timing = the highest signal + 5 per additional distinct
live signal type, bonus capped at +10, total capped at 100. Recomputed on every read; the
decayed value is never stored on the signal row. Base scores and half-lives:
`docs/signal_taxonomy.md`.

## Priority (fit gated by timing)

| Fit | Timing | Priority |
|---|---|---|
| Tier A, or tier B with score ≥ 65 | ≥ 50 | `act_now` → brief + draft + HubSpot task |
| Tier A, or tier B with score ≥ 65 | < 50 | `nurture` |
| Anything else | any | `ignore` |

## Changelog
- 2026-12-07 — fit-v1, timing-v1: initial rules from CLAUDE.md 9 starting weights; confirmed
  unchanged (delegated decision).
