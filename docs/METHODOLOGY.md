# EV Infra Map India — Methodology (D8, Auto-Synced)

## 1. End-to-End Architecture
`Sources (VAHAN, OCM, OSM, MHI PDF, Tata Benchmark, ADM2)` → `Ingest & Standardise` → `Entity Resolution (BallTree + RapidFuzz + Logistic Regression + NetworkX)` → `Spatial Join (ADM2 + H3 Res-8/7)` → `Bounded Non-Charger Class Mix & PCDE` → `4-Lens Gap Scoring (A–D) + AHP + Monte Carlo + Moran's I` → `Diffusion Forecast & Energy/Norm Requirements` → `MCLP ILP Site Optimiser (SciPy HiGHS)` → `FastAPI + Dark-Glass MapLibre Dashboard + Offline Snapshot`.

All parameters, weights, policy norms, and scenario assumptions live in `config/parameters.yaml` (`v1.0.0`) with explicit `source`, `version`, `date`, and `data_origin` fields.

## 2. Charger Master Layer & Entity Resolution (Phase 1)
- **Sources:** Open Charge Map API v3, OpenStreetMap Overpass (`amenity=charging_station`), official MHI/BEE station records parsed from `EV_PCS_Data_29277.pdf`, and gated loaders for BEE EV Yatra / data.gov.in / BHEL. Tata Power EZ Charge (`tata_benchmark_clean.parquet`) is kept strictly isolated as a validation benchmark and never merged into master.
- **Entity Resolution (`180 m` tuned blocking + same-source guard):**
  1. Spatial blocking within `180 m` via Haversine `BallTree` (strict similarity threshold required beyond `100 m`).
  2. Operator alias canonicalization (`Mahavitaran`=`MSEDCL`, `Jio-BP`=`Reliance BP`, etc.), cross-field `name↔operator` brand matching, and same-source operator agreement guard (`tighten_same_source = true`) to prevent collapsing collocated distinct CPO stations.
  3. `LogisticRegression` match classifier (`MH: provisional_rule_seeded`, `KA: provisional_rule_seeded`) -> NetworkX connected components -> source priority merge (`mhi_official_pdf` > `open_charge_map` > `openstreetmap`).

## 3. EV Demand, District Class Mix & PCDE (Phase 2 & 5)
- **District Vehicle-Class Mix (`modelled`):** When per-district VAHAN class exports are absent offline, a bounded (`±30%`) non-charger covariate model balances district class shares via iterative proportional fitting (RAS) so every district sums exactly to its observed `total_ev` and statewide totals match JMK/VAHAN anchors (`e2w` share spread `0.584..0.729` across 35 MH districts).
- **PCDE Weighting:** Converts 6 classes (`e2w`, `e3w`, `e4w_personal`, `e4w_fleet`, `ebus`, `egoods`) into **Public-Charging Demand Equivalents** relative to 1 personal E4W (`2.55 kWh/day`).
- **Exploratory Spatial Disaggregation Check (Non-Circular GroupKFold CV):** 5-fold `GroupKFold` CV uses strictly non-VAHAN, non-charger covariates (`area_km2, nh_corridor_km, substation_proxy_count, urban_area_proxy_km2`) benchmarked against `urban_area_plus_nh_km_proportional_split` as an exploratory spatial check rather than a headline accuracy claim.

## 4. Four-Lens Gap Analysis & AHP (Phase 4)
- **Lens A (Supply-Demand):** `pcde_total / (effective_chargers + 0.5)`, where `effective_chargers = winsorised_chargers * (1 - 0.18) * confidence_factor`.
- **Lens B (Urban Grid Compliance):** H3 res-7 (`3×3 km`, MoP 2022) and H3 res-8 (`1×1 km`, MoP 2024) cell coverage (`modelled` urban extent proxy).
- **Lens C (NH Corridor Spacing in `EPSG:32643`):** Linear-references public stations along `15` MH and `10` KA NH/NE routes and flags gaps exceeding `25 km` (2022), `20 km` (2024), and `100 km` (HDV).
- **Lens D (AHP Composite Score):** Percentile-normalised weighted sum across 6 criteria (`CR = 0.0074 < 0.10`), tested across 1,000 Dirichlet Monte Carlo draws and Global Moran's $I$ / Getis-Ord $G_i^*$.

## 5. Forecasting, Requirements & Site Optimisation (Phase 5 & 6)
- **Honest Aggregate Backtest (`train <= FY2024`, `test FY2025–2026`):** Using state-aggregate EV history (`single_series_assumption = True`), ETS damped MAPE is `5.25%` vs `logistic` diffusion MAPE `6.74%`; saturating diffusion constrains long-horizon FY2030 growth.
- **Requirements & MCLP:** `max(energy_based, norm_based) - effective_supply` with 500-draw Monte Carlo `p10–p90` intervals; exact SciPy HiGHS MILP site selection over H3 demand cells subject to budget and grid-readiness constraints.

## 6. Known Limitations & Provenance Disclosures

> **Geometry Notice:** Corridor geometry is a waypoint approximation where live OSM Overpass `ref=NH*` ways could not be fetched.

| Limitation | Details & Current Pipeline State | Affected Outputs | `data_origin` |
| --- | --- | --- | --- |
| **Modelled Vehicle-Class Mix** | Per-district 6-class VAHAN shares (`e2w..egoods`) are estimated via bounded RAS covariates anchored to statewide JMK/VAHAN fleet shares (`e2w` spread `0.584..0.729`). | `data/processed/mh_district_scored.parquet`, `data/processed/karnataka/ka_district_scored.parquet` | `modelled` |
| **Corridor Geometry Fallback** | Corridor geometry is a waypoint approximation for routes falling back to MoRTH/NHAI city-waypoint polylines (`MH fallback: 15/15`, `KA fallback: 10/10`). | `data/processed/mh_corridor_summary.parquet`, `data/processed/mh_corridor_gaps.parquet`, `ka_corridor_*.parquet` | `modelled` |
| **Single State-Level Forecast Series** | Only one aggregate state EV trajectory is available (`single_series_assumption = True`); district FY2030 curves scale district baseline shares. | `data/processed/mh_forecast.parquet`, `outputs/forecast_backtest_*.csv` | `modelled` |
| **Provisional ER Evaluation Labels** | ER logistic classifier labels are seeded from rule heuristics (`MH: provisional_rule_seeded`, `KA: provisional_rule_seeded`) until >=100 pairs are human-labelled via `tools/er_reviewer.html` + `02b_er_retrain`. | `data/interim/er_metrics*.json`, `data/processed/chargers_master_*.parquet` | `observed` (records) / provisional (eval) |
| **Exploratory Spatial Disaggregation Check** | With `rto_count` removed, 5-fold GroupKFold CV uses only spatial/context features (`area_km2, nh_corridor_km, substation_proxy_count, urban_area_proxy_km2`); `GradientBoostingRegressor (exploratory non-VAHAN spatial GroupKFold CV)` (`84.73%`) vs `urban_area_plus_nh_km_proportional_split` (`220.75%`) is reported strictly as an exploratory check. | `outputs/disaggregation_cv_maharashtra.json`, `outputs/disaggregation_cv_karnataka.json` | `modelled` |
| **Synthetic Substation Grid Proxy** | Live DISCOM feeder/substation capacity data is unavailable; nearest-substation distances and grid penalties in MCLP use synthetic spatial proxies. | `data/processed/mh_context_layers/substations.parquet`, `outputs/sites_*.csv` | `synthetic` |
| **Missing OCM Key for Karnataka** | Open Charge Map returned `0` Karnataka records because `OCM_API_KEY` was omitted/unconfigured at ingest; KA relies on MHI Official PDF + live OSM Overpass. | `data/processed/karnataka/chargers_raw_karnataka.parquet`, `chargers_master_karnataka.parquet` | `observed` (partial coverage) |
| **Unavailable BEE EV Yatra & data.gov.in APIs** | Gated portals (`bee_ev_yatra`, `data_gov_in`, `bhel_ev`) timed out or require portal auth (`gated_api_unavailable`), covered via MHI Consolidated PDF + OCM + OSM. | `outputs/ingest_sources_maharashtra.json`, `outputs/ingest_sources_karnataka.json` | `observed` (fallback to MHI PDF) |
