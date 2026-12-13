# EV Infra Map India — Jury Q&A Pack (20 Questions, Auto-Synced)

All metrics below are pulled dynamically from verified pipeline artifacts at doc-build time.

### 1. Why do national and state charger counts conflict across MHI, OCM, OSM, and CPO portals?
Different portals mix units (station vs charger vs connector), include restricted/private chargers, or omit duplicate cleanup. Our Maharashtra ingest collects `4,177` MHI stations (`10,334` connectors), `167` OCM records, and `91` OSM records into `4,099` deduplicated master stations and `4,004` public stations inside ADM2 borders (`docs/VALIDATION.md`, `outputs/ingest_sources_maharashtra.json`).

### 2. Why not rank districts using a simple EVs-per-charger ratio?
A 2-wheeler (`0.38 kWh/day` public need) draws far less public charger load than an e-Bus (`64.6 kWh/day`). Weighting 6 classes into PCDE prevents rural 2W-heavy districts from looking identical to 4W/fleet corridors (`config/parameters.yaml`, `data/processed/mh_district_scored.parquet`).

### 3. Why is the district vehicle-class mix flagged as `modelled` instead of `observed`?
Offline VAHAN district tables give aggregate EV counts (`682,537` across 35 MH districts), not all 6 classes per district. Bounded RAS covariate allocation yields `e2w` share spread `0.584..0.729` anchored to JMK state class totals (`outputs/disaggregation_cv_maharashtra.json`, `docs/METHODOLOGY.md`).

### 4. How were the FY2030 EV forecasts validated without misleading per-class claims?
Because only one aggregate historical state series is available offline (`single_series_assumption = True`), we run one rolling-origin backtest (train <= FY2024, test FY2025-2026): damped ETS MAPE is `5.25%` vs `logistic` diffusion MAPE `6.74%`, projecting `1,501,576` MH EVs in FY2030 (`outputs/forecast_backtest_maharashtra.csv`).

### 5. Which layers are synthetic or modelled vs observed?
District totals, MHI/OSM/OCM chargers, and Tata stations are `observed`; district class mix (`std=0.0431`), urban grid proxies, NH waypoint corridors, and diffusion forecasts are `modelled`; substation distance penalties (`150` points) are `synthetic`. Every table/UI view shows provenance badges (`docs/DATA_CATALOGUE.md`, `docs/METHODOLOGY.md`).

### 6. Why does the MCLP MILP optimiser sometimes match greedy or beat p-Median?
Greedy can perform closely when top-demand H3 hubs are well separated, whereas p-Median minimizes average travel distance rather than threshold coverage. On top-35 MH selection, HiGHS MILP covers `6.61%` PCDE demand vs Greedy `6.61%` and p-Median `4.15%` in `0.087s` (`data/processed/_manifest.json`, `data/processed/mh_mclp_sites.parquet`).

### 7. Why did you choose Karnataka as the second-state transfer test?
Karnataka validates full state-agnostic pipeline reuse with zero code edits across `29` ADM2 districts (`860,000` EVs), `4,158` master stations, and `10` NH corridors (`top gaps: Gadag (82.01), Yadgir (69.68), Shimoga (69.65)`) (`docs/VALIDATION.md`, `data/processed/karnataka/ka_district_scored.parquet`).

### 8. What changed after the Karnataka & Maharashtra Entity Resolution merge audit?
Auditing `100` random merged clusters caught collocated distinct-CPO collapses (e.g., BPCL+OLA). Enabling `tighten_same_source: true` raised KA master stations from `3,648` to `4,158` (`mixed_operator_clusters = 2`) and MH from `3,882` to `4,099` (`outputs/merge_audit_karnataka.csv`, `outputs/merge_audit_maharashtra.csv`).

### 9. What changes when scaling EV Infra Map India to all 36 States/UTs?
Moving national requires PostGIS + `pg_tileserv` vector tiles, automated monthly VAHAN connectors + weekly OCM/OSM/OCPI jobs, DISCOM feeder hosting-capacity tables, and state-specific `config/parameters.yaml` entries — no core scoring rewrite (`docs/SCALABILITY.md`, `config/parameters.yaml`).

### 10. Which evaluation metrics are still awaiting human verification?
ER metrics currently rely on provisional rule-seeded labels (`MH F1 = 0.9237`, `KA provisional F1 = 0.9992`), and `40` spot-check stations (`0 of 40 verified`) await CPO/Maps checks via `tools/er_reviewer.html` and `tools/ingest_spotcheck.py` (`docs/VALIDATION.md`, `data/interim/spotcheck.csv`).

### 11. Why did you remove `rto_count` from spatial disaggregation CV?
`rto_count` comes from VAHAN's RTO table and leaked structural closeness to demand. Removing it leaves purely spatial/context features (`area_km2, nh_corridor_km, substation_proxy_count, urban_area_proxy_km2`), where LightGBM (`84.73%`) is compared honestly against `urban_area_plus_nh_km_proportional_split` (`220.75%`) as an exploratory check (`outputs/disaggregation_cv_maharashtra.json`, `tests/test_pipeline.py`).

### 12. How do you verify that AHP weights are mathematically coherent?
Weights derive from a 6x6 pairwise matrix in `config/parameters.yaml` with Consistency Ratio `CR = 0.0074`, strictly asserted `< 0.10` in code (`config/parameters.yaml`, `data/processed/mh_district_scored.parquet`).

### 13. How stable are district priorities if a jury member prefers different weights?
Across `1,000` Dirichlet Monte Carlo weight perturbations around the AHP vector, mean Kendall's tau rank correlation is `0.8959`, confirming stable priority tiers (`outputs/rank_stability_maharashtra.csv`, `outputs/rank_stability_maharashtra.png`).

### 14. Is the EV charging gap spatially random or clustered?
Global Moran's I on MH 2024 composite gap scores is `0.3587` (`p = 0.0020`), quantifying regional clustering (`Top 3: Amravati (86.97), Akola (75.96), Yavatmal (73.45)`) (`data/processed/mh_district_scored.parquet`, `docs/VALIDATION.md`).

### 15. How does switching between MoP 2022 and MoP 2024 norms change compliance?
MoP 2022 tests `3x3 km` urban grids (`H3 res-7`) and `25 km` corridor spacing; MoP 2024 tightens to `1x1 km` (`H3 res-8`) and `20 km` corridors (`100 km` HDV). Both are precomputed so the UI flips in one click (`config/parameters.yaml`, `frontend/index.html`).

### 16. How reliable is the NH highway corridor geometry right now?
Audited in metric `EPSG:32643`, worst MH gap is `133.9 km` on `NE-6_Samruddhi`. Corridor geometry is a waypoint approximation wherever Overpass failed (`MH sources: morth_nhai_waypoint_fallback`), flagged with a `Modelled geometry` badge in the UI and exports (`data/processed/mh_corridor_summary.parquet`, `docs/METHODOLOGY.md`).

### 17. Why were Tata Power EZ Charge records excluded from the master supply layer?
`2,573` India Tata records (`248` MH public) are isolated as an independent validation benchmark (`recall = 51.21%` within `150 m`) so evaluation stays uncontaminated (`data/processed/tata_benchmark_clean.parquet`, `docs/VALIDATION.md`).

### 18. How does the FY2030 charger estimator avoid single magic multipliers?
Net need takes `max(energy_based, norm_based) - effective_supply` across vehicle classes (`18%` non-operational discount), bounded by `500`-draw Monte Carlo `p10-p90` uncertainty ranges (`43,628` MH baseline net chargers) (`pipeline/08_requirements.py`, `data/processed/mh_requirements.parquet`).

### 19. How are OSM charger-count outliers (e.g. Sangli) handled?
Extreme per-station connector counts from noisy OSM tags are winsorised via the documented quantile/cap rule in `config/parameters.yaml`, with both raw and effective functional counts tracked (`config/parameters.yaml`, `data/processed/mh_district_scored.parquet`).

### 20. What guarantees the dashboard works if Techfest hall Wi-Fi drops?
Passing `?demo=offline` loads the self-contained multi-state `snapshot/offline_snapshot.json` (both MH and KA precomputed), recomputes AHP live weights in browser JS, and switches cleanly to offline mode (`snapshot/offline_snapshot.json`, `docs/DEMO.md`).

