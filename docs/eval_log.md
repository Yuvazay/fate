# Extraction eval log

One entry per eval run that informs a decision (`radar eval run --prompt-version vN --log
"<change>" --decision keep|revert`). Format: see the `eval-harness` skill. Report real
numbers only; targets are goals, not guarantees.

The label set so far is the **synthetic** 10-filing set (`scripts/make_mock_data.py`,
labels generated from the same source data). Numbers on real BRSR filings will differ.

## 2026-12-06: baseline: v1 prompts, ps-v1, synthetic 10-filing set
- prompt_version v1 / model gemini-3.5-flash-lite, rules / page selection ps-v1
- label set 92d835a70fee, 10 docs
- overall accuracy: 91.9% → 91.9%

| field | n | accuracy (prev → now) | value acc. | page acc. |
|---|---|---|---|---|
| assurance_status | 10 | 80.0% → 80.0% | n/a | 100.0% |
| data_collection_notes | 10 | 90.0% → 90.0% | n/a | 50.0% |
| energy_intensity | 10 | 90.0% → 90.0% | 90.0% | 90.0% |
| facility_count_international | 10 | 90.0% → 90.0% | 90.0% | 90.0% |
| facility_count_national | 10 | 90.0% → 90.0% | 90.0% | 90.0% |
| facility_count_offices | 10 | 90.0% → 90.0% | 50.0% | 50.0% |
| facility_count_plants | 10 | 90.0% → 90.0% | 50.0% | 50.0% |
| facility_count_total | 10 | 100.0% → 100.0% | 100.0% | 100.0% |
| green_building_certification | 10 | 100.0% → 100.0% | n/a | 100.0% |
| iso_14001 | 10 | 100.0% → 100.0% | 100.0% | 100.0% |
| iso_45001 | 10 | 100.0% → 100.0% | 100.0% | 100.0% |
| iso_50001 | 10 | 100.0% → 100.0% | 100.0% | 100.0% |
| renewable_energy_consumption | 10 | 90.0% → 90.0% | 90.0% | 90.0% |
| scope1_emissions | 10 | 90.0% → 90.0% | 90.0% | 90.0% |
| scope2_emissions | 10 | 90.0% → 90.0% | 90.0% | 90.0% |
| sector | 10 | 90.0% → 90.0% | n/a | 90.0% |
| states_countries_of_operation | 10 | 90.0% → 90.0% | n/a | 90.0% |
| sustainability_targets | 10 | 90.0% → 90.0% | n/a | 87.5% |
| total_energy_consumption | 10 | 90.0% → 90.0% | 90.0% | 90.0% |
| waste_generated | 10 | 90.0% → 90.0% | 90.0% | 90.0% |
| water_withdrawal | 10 | 90.0% → 90.0% | 90.0% | 90.0% |

- top miss reasons: ocr: 12, false_null: 2, label_error: 2, wrong_page: 1
- decision: keep

## 2026-12-06: v2 prompts (Total-row plants/offices, negative assurance, estimated-data notes) + ps-v2 keywords + table detection
- prompt_version v2 / model gemini-3.5-flash-lite, rules / page selection ps-v2
- label set 92d835a70fee, 10 docs
- overall accuracy: 94.3% → 94.3%

| field | n | accuracy (prev → now) | value acc. | page acc. |
|---|---|---|---|---|
| assurance_status | 10 | 100.0% → 100.0% | n/a | 100.0% |
| data_collection_notes | 10 | 100.0% → 100.0% | n/a | 100.0% |
| energy_intensity | 10 | 90.0% → 90.0% | 90.0% | 90.0% |
| facility_count_international | 10 | 90.0% → 90.0% | 90.0% | 90.0% |
| facility_count_national | 10 | 90.0% → 90.0% | 90.0% | 90.0% |
| facility_count_offices | 10 | 100.0% → 100.0% | 100.0% | 100.0% |
| facility_count_plants | 10 | 100.0% → 100.0% | 100.0% | 100.0% |
| facility_count_total | 10 | 100.0% → 100.0% | 100.0% | 100.0% |
| green_building_certification | 10 | 100.0% → 100.0% | n/a | 100.0% |
| iso_14001 | 10 | 100.0% → 100.0% | 100.0% | 100.0% |
| iso_45001 | 10 | 100.0% → 100.0% | 100.0% | 100.0% |
| iso_50001 | 10 | 100.0% → 100.0% | 100.0% | 100.0% |
| renewable_energy_consumption | 10 | 90.0% → 90.0% | 90.0% | 90.0% |
| scope1_emissions | 10 | 90.0% → 90.0% | 90.0% | 90.0% |
| scope2_emissions | 10 | 90.0% → 90.0% | 90.0% | 90.0% |
| sector | 10 | 90.0% → 90.0% | n/a | 90.0% |
| states_countries_of_operation | 10 | 90.0% → 90.0% | n/a | 90.0% |
| sustainability_targets | 10 | 90.0% → 90.0% | n/a | 87.5% |
| total_energy_consumption | 10 | 90.0% → 90.0% | 90.0% | 90.0% |
| waste_generated | 10 | 90.0% → 90.0% | 90.0% | 90.0% |
| water_withdrawal | 10 | 90.0% → 90.0% | 90.0% | 90.0% |

- top miss reasons: ocr: 12
- decision: keep
