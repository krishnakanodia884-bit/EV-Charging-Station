# EV Infra Map India — Validation Report (D7)

- **Generated (UTC):** 2026-12-10T08:00:41.477206+00:00
- **Parameter Config Version:** `1.0.0`

## 1. Count Reconciliation (Definition-Aware)

Public charger figures differ across portals due to unit definitions (station vs charger vs connector), operational status, and private/restricted inclusion:

| Source / Layer | Geographic Scope | Unit | Count | Status & Notes |
| --- | --- | --- | ---: | --- |
| Open Charge Map (OCM v3) | Maharashtra | station | 167 | `observed_cached_or_live` |
| OpenStreetMap Overpass | Maharashtra | station | 91 | `observed_cached_or_live` |
| Official MHI / BEE Consolidated List (EV_PCS_Data_29277.pdf) | Maharashtra | station / connector | 4,177 | `observed_pdf` (`6,309` connectors, `1419` PSU/utility stns) |
| BEE EV Yatra Portal | Maharashtra | station | 0 | `unavailable_offline_fallback_mhi_pdf` |
| data.gov.in EV PCS Open Data API | Maharashtra | station | 0 | `unavailable_no_api_key_fallback_mhi` |
| BHEL EV Charging Network List | Maharashtra | station | 0 | `unavailable_offline_fallback_mhi_psu` |
| **Merged Master Layer (Deduplicated)** | **MH BBox** | **Station** | **4,099** | Entity-resolved (`30` multi-source corroborated) |
| **Enriched Public MH Layer (Inside Borders)** | **Maharashtra (35 districts)** | **Station / Charger** | **4,004 / 6,160** | Restricted/spillover dropped; 18% non-op discount applied |
| Tata Power EZ Charge (Isolated Benchmark) | Maharashtra (public) | Station / Connector | 248 / 512 | Kept isolated for recall validation only |
| Round 1 Submission Reference (Dec 2025) | Maharashtra | Station | 4,166 | Mixed CPO/govt total cited in PDF §2.2 |

## 2. Entity Resolution Quality

- **Classifier:** `LogisticRegression` (label status: `provisional_rule_seeded`)
- **Blocking & Matching Tuning (Before → After):** Expanded BallTree block radius from `100 m` → `180 m` (with strict similarity gate beyond `100 m`), added operator canonical aliases (`Mahavitaran`=`MSEDCL`, `Jio-BP`=`Reliance BP`, `Tesla/Tesco ChargeZone`) and cross-field `name↔operator` brand matching because OSM/OCM often store CPO brand in `name` while MHI stores street address in `name`. Multi-source corroborated stations increased from `19` → `30`.
- **Pairs Evaluated:** `1498` total (`1019` train / `479` held-out test)
- **Held-out Provisional Precision:** `0.9258` | **Recall:** `0.9217` | **F1:** `0.9237` *(provisional heuristic labels pending human review in `data/interim/er_labels_to_review.csv`)*
- **Same-Source & Mixed-Operator Merge Audit (`outputs/merge_audit_maharashtra.csv`):** `262` multi-member clusters, `12` mixed-operator clusters, `4` clusters >4 members, `0` weak-text distance-only edges (`tighten_same_source = None`).
- **Tata MH Public Benchmark Recall (<= 150 m):** `127/248` (`51.21%`)

## 3. Forecast Rolling-Origin Backtest (Train <= FY2024, Test FY2025-FY2026)

> [!NOTE]
> Only a single state-level aggregate EV trajectory exists locally (`single_series_assumption = True`). Rather than reporting duplicated per-class MAPEs, one state-level backtest is reported below, and district class shares (`e2w`..`egoods`) are modelled separately via non-charger covariates anchored to published JMK/VAHAN state totals.

| Scope | Long-Term Curve | Near-Term Winner (FY25-26) | Diffusion MAPE (%) | ETS Baseline MAPE (%) | FY26 State EVs | FY30 Baseline Mult |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| `state_aggregate_total_ev` | logistic | ets_damped | 6.74 | 5.25 | 682,537 | 2.2x |

- **Model Selection Rationale:** Single state aggregate EV history used (per-class VAHAN history unavailable offline). Near-term FY25-26 backtest winner=ets_damped (ETS MAPE=5.25% vs logistic MAPE=6.74%); saturating logistic S-curve used for FY2030 horizon to enforce bounded market carrying capacity K.
- **Anchored FY26 Statewide Vehicle-Class Breakdown (`modelled` district mix, non-charger RAS):** `e2w`: 423,174, `e3w`: 92,145, `e4w_personal`: 126,266, `e4w_fleet`: 27,303, `ebus`: 3,412, `egoods`: 10,237

## 4. Spot-Check Sample (`data/interim/spotcheck.csv`)

- Generated **40** stratified stations across Mumbai, Pune, Nagpur, and remaining Maharashtra districts for manual CPO-app / Google Maps verification (`0 of 40 verified` pending human input via `python -m tools.ingest_spotcheck`).

## 5. Robustness & Sanity Checks

- **District Vehicle-Class Mix Spread (`e2w / total_ev`):** `0.5840` to `0.7286` (`std = 0.0431`, `data_origin = modelled`).
- **Exploratory EV Disaggregation Spatial Check (Non-Circular GroupKFold CV):** Features = `area_km2, nh_corridor_km, substation_proxy_count, urban_area_proxy_km2` (zero VAHAN or supply/charger leakage; exploratory check only, not a headline accuracy claim). `GradientBoostingRegressor (exploratory non-VAHAN spatial GroupKFold CV)` achieved CV MAPE = `84.73%` (RMSE `24634.96`) vs stronger baseline `urban_area_plus_nh_km_proportional_split` MAPE = `220.75%` (RMSE `24866.1`).
- **AHP Consistency Ratio (CR):** `0.0074` (< 0.10 threshold asserted).
- **Monte Carlo Weight Perturbation (1,000 Dirichlet draws):** Mean Kendall's $\tau$ = `0.8959` (saved to `outputs/rank_stability_maharashtra.csv` & `.png`).
- **Spatial Autocorrelation (Gap Score 2024):** Global Moran's $I$ = `0.3587` ($p$ = `0.0020`).
- **MCLP Site Optimiser vs Baselines:** Solver `SciPy-HiGHS-MILP` achieved `6.61%` PCDE coverage vs Greedy `6.61%` and p-Median `4.15%` in `0.087s`.
- **Top 5 Underserved Maharashtra Districts (2024 MoP Norm):** Amravati (86.97), Akola (75.96), Yavatmal (73.45), Beed (70.46), Gondia (70.2)
- **NH Corridor Audit (`EPSG:32643`):** 15 corridors audited; worst gap = `133.9 km` on `NE-6_Samruddhi`.

## 6. Second-State Transfer Test (Karnataka)

- **Raw Sources Ingested:** `6,234` records (`mhi_official_pdf: 6141, openstreetmap: 93`)
- **Entity Resolution:** `4,158` deduplicated master stations (multi-source corroborated = `6`, ER F1 = `0.9992` [provisional — rule-seeded heuristic labels], Tata recall = `46.6%`)
- **Merge Audit (`outputs/merge_audit_karnataka.csv`):** `931` multi-member clusters, `2` mixed-operator clusters, `123` clusters >4 members, `0` weak-text distance-only edges (`tighten_same_source = None`).
- **Districts Scored:** `29` (`860,000` modelled EVs; `e2w` share spread `0.585..0.708`)
- **Public Stations Inside Karnataka Borders:** `4,115` stations (`5,410` chargers)
- **NH Corridors Audited (`EPSG:32643`):** `10` corridors, max gap `122.4 km` (sources: `morth_nhai_waypoint_fallback`)
- **Exploratory Disaggregation Spatial Check:** Selected `urban_plus_nh_proportional_baseline` (GBM CV MAPE `48.35%` vs `urban_area_plus_nh_km_proportional_split` `68.91%`; exploratory check only, zero VAHAN/supply features)
- **State Forecast Backtest MAPE:** `6.74%` (ETS baseline `5.25%`, single-series assumption = `True`)
- **MCLP Recommended Sites Generated:** `35` (top site: `Dharwad Municipal Parking (A8952)` in `Dharwad`)
- **Top 3 Underserved Karnataka Districts:** Gadag (82.01), Yadgir (69.68), Shimoga (69.65)

## 7. Known Limitations & Pending Human Verification

- **Modelled / Synthetic Components:** District class mix (`modelled` non-charger RAS), urban H3 grid proxy (`modelled` pending GHSL/WorldCover raster), NH corridor spine waypoints (`modelled` MoRTH/NHAI alignment fallback when Overpass was unreachable), substation-distance grid readiness (`synthetic` proxy), and single-series aggregate EV curve (`modelled` pending observed per-class monthly VAHAN downloads).
- **Provisional ER Metrics:** Held-out ER Precision/Recall/F1 currently come from rule-seeded provisional pairs (`provisional_rule_seeded`). Human labelling of `data/interim/er_labels_to_review.csv` (`>= 100` pairs) followed by `python -m pipeline.02b_er_retrain` upgrades this to `human_verified`.
- **Spot-Check Sample:** `data/interim/spotcheck.csv` (`40` stations) requires manual verification on CPO apps / Google Maps followed by `python -m tools.ingest_spotcheck`.