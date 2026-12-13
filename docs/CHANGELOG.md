# Changelog — EV Infra Map India

## Phase 0 — Repo Structure, Config, Secrets Fix & Data Audit (2026-12-09)
- Reorganized repository into modular layout: `config/`, `pipeline/`, `backend/`, `frontend/`, `tests/`, `notebooks/`, `outputs/`, `docs/`, `snapshot/`, `logs/`.
- Created versioned parameter store `config/parameters.yaml` (`v1.0.0`).
- **Security fix:** Removed hardcoded `OCM_API_KEY` literal from `step1.ipynb` and moved notebook to `notebooks/step1.ipynb`. Added `.env.example`, `.gitignore`, `.dockerignore`, `requirements.txt`, `Dockerfile`, `docker-compose.yml`, and `Makefile`.
- Executed `python -m pipeline.00_audit` -> `docs/DATA_AUDIT.md`.
- Documented Section 11 fallback decisions (sandboxed offline environment):
  1. `OCM_API_KEY`: loaded via env var only; cached OCM+OSM + official MHI PDF used offline.
  2. Monthly VAHAN class-wise Excel: not present locally; class split & monthly trend use documented JMK Research / IESA Maharashtra fallbacks flagged as `modelled`.
  3. Internet downloads: sandbox blocks external network; pipeline uses cached `data/raw/` and `data/processed/` plus documented fallbacks.
  4. Frontend: enhanced single-file `frontend/index.html` (MapLibre GL + offline snapshot fallback) for zero-build portability.
  5. Human ER/spot-check verification: `data/interim/er_labels.csv` and `data/interim/spotcheck.csv` generated with blank human verification columns.

## Phases 1–6 — Maharashtra End-to-End Pipeline (2026-12-09)
- **Phase 1 (`01_ingest_chargers.py`, `01b_clean_tata_benchmark.py`, `02_entity_resolution.py`):** Parsed 4,177 official MHI stations (5,741 connector rows) from `EV_PCS_Data_29277.pdf`, merged with 167 OCM + 91 OSM (`4,435` raw) -> `3,964` deduplicated master stations via BallTree + RapidFuzz + LogisticRegression (`F1 = 0.9543`, Tata MH public recall `51.21%`).
- **Phase 2 (`01c_vahan_rto_to_district.py`, `05_ev_disaggregation.py`):** Aggregated 58 RTOs -> 35 districts (`682,537` EVs), applied 6-class PCDE weighting (`711,781.4` 4W-equiv PCDE, `1,815,042.6` kWh/day public demand), and ran 5-fold spatial GroupKFold `GradientBoostingRegressor` CV.
- **Phase 3 (`03_spatial_join_h3.py`, `04_context_layers.py`):** Spatially joined `3,870` public MH stations into 35 districts, built `13,208` urban H3 res-8 cells, `6` NH corridors, `123` synthetic substation proxies, and `13,542` PM E-DRIVE candidate sites.
- **Phase 4 (`06_gap_lenses.py`):** Computed Lenses A, B (`2022` & `2024`), C (483 NH corridor segments audited in `EPSG:32643`), and D (AHP eigenvector `CR = 0.0074 < 0.10`); 1,000-draw Monte Carlo sensitivity (`Kendall's tau = 0.892`); Global Moran's `I = 0.423 (p = 0.002)` & Getis-Ord `Gi*`.
- **Phase 5 (`07_forecast.py`, `08_requirements.py`):** Fitted Logistic/Gompertz/Bass diffusion curves (`mean backtest MAPE = 6.74%`, FY30 Baseline `1,774,599` EVs), energy- vs norm-based requirements (`54,046` additional chargers under MoP 2022 Baseline), Monte Carlo `p10–p90` bands, and Tornado sensitivity chart.
- **Phase 6 (`09_site_optimiser.py`):** Solved statewide MCLP ILP (`SciPy-HiGHS-MILP`, `0.483s`) for 35 ranked sites and benchmarked against Greedy & p-Median baselines.

## Phases 7, 8 & 10 — Modular FastAPI, Dashboard, Snapshot & Docs (2026-12-09)
- Refactored `backend/` into `schemas.py`, `services/data_store.py`, and 7 routers (`meta`, `districts`, `chargers`, `corridors`, `forecast`, `sites`, `export` incl. CSV/XLSX/GeoJSON/PDF).
- Upgraded `frontend/index.html` with 6-criteria live AHP sliders, norm switch (`2022` vs `2024`), scenario selector, NH corridor & MCLP site layers, H3 coverage toggle, ranking & analytics tabs, and `?demo=offline` frozen snapshot fallback (`snapshot/offline_snapshot.json`, `3,710.3 KB`).
- Generated `docs/METHODOLOGY.md`, `docs/SCALABILITY.md`, `docs/PARAMETERS.md`, `docs/DEMO.md`, and `README.md`. All 9 tests in `tests/` passed.

## Finale Hardening, Correctness & Multi-State Release (2026-12-10)
- **P0-1 (District Class Mix):** Implemented bounded non-charger covariate RAS allocation (`config/parameters.yaml` `class_mix_model`) in `pipeline/05_ev_disaggregation.py`. `e2w` share now varies across districts (`0.584..0.729`, `std = 0.0431` in MH; `0.585..0.708` in KA) while reconciling district `total_ev` and state JMK/VAHAN anchors.
- **P0-2 (Honest Aggregate Forecasting):** Refactored `pipeline/07_forecast.py` to fit once on the single aggregate state history (`single_series_assumption = True`) rather than emitting duplicate fake per-class MAPEs; reports single state-level backtest (`ETS damped = 5.25%` vs `Logistic = 6.74%`) and explains S-curve carrying capacity $K$ for FY2030.
- **P0-3 (Non-Circular Disaggregation CV):** Removed all supply/charger features (`open_stations`, `tata_pub_stations`) from `05_ev_disaggregation.py` (`FORBIDDEN_SUPPLY_FEATURES` asserted), and added naive `urban_area_proportional_split` baseline under 5-fold `GroupKFold` CV.
- **P0-4 & P0-5 (ER Tuning & Human Verification Tooling):** Tuned ER (`180 m` radius + operator canonical aliases + cross-field `name↔operator` brand similarity -> MH multi-source corroborated improved `19 -> 30`). Added `tools/label_pairs.py` (`er_labels_to_review.csv` + `tools/er_reviewer.html`), `pipeline/02b_er_retrain.py` (clean exit if `< 100` human rows), and `tools/ingest_spotcheck.py` (reports `0 of 40 verified` when empty).
- **P1-1..P1-4 (Karnataka Live OSM, Multi-State API/UI & 15/10 NH Corridors):** Pulled `93` live OSM chargers for Karnataka alongside `6,141` MHI PDF rows (`3,648` master stations, `6` multi-source matches, garbled `(fffff)` names fixed), expanded NH audit to `15` MH (`856` segments) + `10` KA (`659` segments) corridors, added BEE EV Yatra / data.gov.in / BHEL source provenance (`outputs/ingest_sources_*.json`), and added `?state=maharashtra|karnataka` to all 7 routers & multi-state offline snapshot (`7.88 MB`).
- **P1-5 (Reproducibility & CI):** Switched MCLP ILP primary solver to in-process `SciPy-HiGHS-MILP`, pinned dependencies in `requirements.txt` & `requirements.lock`, added `.github/workflows/ci.yml`, and expanded `tests/` to 12 tests.
- **P1-6 (Dark Navy Glass UI):** Updated `frontend/index.html` to deep navy frosted glass default (`data-theme="dark"` with light toggle), collapsible left control panel, provenance badges (`Observed`/`Modelled`/`Synthetic`), `Top 10 | Top 20 | All` pill controls, and interactive Maharashtra/Karnataka state switcher.
- **P2-1..P2-3 (Docs, Cleanup & Finale Assets):** Auto-generated `docs/VALIDATION.md`, `PARAMETERS.md`, `DATA_CATALOGUE.md`, `METHODOLOGY.md`, and `DEMO.md` (fixing Kendall's tau claim to exact `0.895`); removed `111.zip`, `__pycache__/`, and duplicate `frontend/offline_snapshot.*`; moved legacy `EV_OOP_Project/` to `archive/`; added `tools/record_demo.py` and generated 10-slide `outputs/EV_Infra_Map_India_Finale_Deck.pptx` + 1-page A4 `outputs/EV_Infra_Method_Scalability_Handout.pdf`.

## Finale Polish & Audit Verification (`T1`–`T11`, 2026-12-10)
- **T1 (Secret Hygiene):** Replaced exposed key in `.env.example` with `OCM_API_KEY=your_key_here`; added `tools/check_secrets.py` + CI secret check step; full tree scan confirmed zero secret strings remain.
- **T2 (Clean Dependency Lock):** Deleted bloated Anaconda lockfile; generated clean UTF-8 no-BOM `requirements.lock` (`58` packages via clean venv) and enforced lockfile install + API smoke test in `.github/workflows/ci.yml`.
- **T3 (Honest Highway Geometry):** Added live Overpass `ref=NH*` multi-mirror lookup with per-corridor fallback tracking in `pipeline/04_context_layers.py`; exposed geometry `source` in UI corridor table/legend (`Modelled geometry`), `/api/requirements?level=corridor`, and XLSX `Corridors` sheet; disclosed `"corridor geometry is a waypoint approximation"` in `docs/METHODOLOGY.md` and handout PDF.
- **T4 (Karnataka & MH Merge Audit):** Built `tools/merge_audit.py` (`outputs/merge_audit_*.csv/json`) and enabled `tighten_same_source: true` in `config/parameters.yaml` / `pipeline/02_entity_resolution.py`; KA master stations updated `3,648 -> 4,158` (`mixed_operator_clusters: 33 -> 2`) and MH `3,882 -> 4,099` (`mixed_operator_clusters: 32 -> 12`); labelled KA ER F1 explicitly as `provisional` everywhere.
- **T5 (Disaggregation Honesty):** Removed `rto_count` (`FORBIDDEN_DISAGG_FEATURES`) from `pipeline/05_ev_disaggregation.py` and replaced naive baseline with `urban_area_plus_nh_km_proportional_split`; flagged output as `exploratory_check_only` and enforced via `tests/test_pipeline.py`.
- **T6 & T10 (Known Limitations & Jury Q&A Pack):** Generated programmatic `## 6. Known Limitations & Provenance Disclosures` in `docs/METHODOLOGY.md` + 20-question `docs/JURY_QA.md` citing exact outputs; linked from `README.md` and slide 10.
- **T7 (Native Editable Finale Deck):** Rebuilt `outputs/EV_Infra_Map_India_Finale_Deck.pptx` with `python-pptx` using native dark-navy text shapes, PowerPoint tables, real charts, and presenter notes across all 10 slides (team credits in slide 10 footer).
- **T8 (Cross-Platform Playwright Recorder):** Upgraded `tools/record_demo.py` to auto-start `uvicorn`, auto-detect Chromium/Chrome/Edge cross-platform, capture >=12 PNG screenshots (`1280x800` & `390x844`) in `docs/screens/` + `outputs/demo_run.webm`, and fail non-zero on console errors.
- **T9 (Human-in-the-Loop Tooling):** Updated `tools/label_pairs.py` so `tools/er_reviewer.html` exports directly into `er_labels.csv` (`human_verified_match` & `label_origin="human"`); added "Hand-labelling in 30 minutes" to `README.md` and verified 5-row temp-file dry run cleanly.
- **T11 (Cleanup & Verification):** Moved `EV_INFRA_COMPLETION_PROMPT.md` into `docs/prompts/`, cleared `__pycache__/` and `*.pyc`, and verified `gen_docs`, `10_validation`, API smoke test, secret check, and full `unittest` suite.

## Deployment Hardening (2026-12-13)
- Updated `Dockerfile` to install from pinned `requirements.lock`, copy `docs/*.md` (fixing `/docs/methodology` inside containers), include a `/api/health` `HEALTHCHECK`, and bind dynamic `${PORT:-8000}` for PaaS compatibility (Render, Railway, Cloud Run).
- Expanded `.dockerignore` (`docs/screens`, `docs/prompts`, `outputs`, `archive`, `tools`, `tests`, `.github`) to keep the Docker build context lean.
- Updated `docker-compose.yml` with `healthcheck` and `APP_ENV=production`, added `render.yaml` Blueprint for Render Docker deployment, enabled `GZipMiddleware` in `backend/main.py`, and documented container deployment in `README.md`.
