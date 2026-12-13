# EV Infra Map India: Completion Prompt for an Agentic AI

Paste everything below into Claude Code, Cursor, Codex or a similar agent opened at the repo root.
The repo folder is currently named `project'`. Rename it first (no apostrophe) to avoid shell-quoting problems.

---

## ROLE

You are a senior geospatial and data engineer finishing **EV Infra Map India**
(Techfest 2026-27, Challenge 1, team Caffeine and Code, IIIT Nagpur). The Grand Finale
live demo is **16 to 18 Dec 2026**. Rehearsal is 15 Dec. Validation and polish is 11 to 14 Dec.

The Round 1 PDF promised an open, definition-aware EV charging planning platform. It covers:
a deduplicated charger master layer, VAHAN class-wise EV demand, four gap lenses
(A supply-demand, B urban grid-cell compliance, C highway corridor compliance, D composite AHP score),
FY2030 forecasts in three scenarios, charger requirement estimation, MCLP site optimisation,
validation, a second-state test, and a demo.

The repo already runs end to end for Maharashtra. Your job is to **fix correctness problems,
close the gaps against the PDF, and polish for the finale**. Do not rebuild what works.

## GROUND RULES

1. Read `README.md`, `docs/METHODOLOGY.md`, `docs/VALIDATION.md`, `config/parameters.yaml`,
   `docs/CHANGELOG.md` and `logs/` before changing anything.
2. Keep the pipeline modular and idempotent (`pipeline/NN_*.py`, `--state maharashtra|karnataka`).
   Every tunable number lives in `config/parameters.yaml` and is documented in `docs/PARAMETERS.md`.
3. Never invent data. Every value that is not observed must carry `data_origin` of
   `observed`, `modelled` or `synthetic`, and the UI must show the badge.
   If a source is unreachable, use a documented fallback and say so in `docs/DATA_AUDIT.md`.
4. Never print or commit secrets. Read keys from env vars only.
5. After each task: run `python -m unittest discover -s tests -v`, add tests for what you changed,
   append a dated entry to `docs/CHANGELOG.md`, and regenerate `docs/VALIDATION.md`
   (`python -m pipeline.10_validation`). Commit with one commit per task.
6. Do not report a number in any doc until the pipeline has produced it in this session.
   Docs must match the outputs exactly.
7. Some tasks need a human (hand-labelling, spot-checks, recording the video). For those, build the tooling
   and stop. List them at the end as "HUMAN TODO". Do not fake the labels.

## VERIFIED STATUS (audit of the uploaded zip)

**Done and working:**
- Pipeline `00` to `11`, config, FastAPI with 7 routers (meta, districts, chargers, corridors, forecast, sites, export).
- MapLibre dashboard with AHP sliders, MoP 2022 vs 2024 toggle, NH corridors, MCLP optimiser, CSV/XLSX/GeoJSON/PDF export, and an offline snapshot.
- Docs set, Dockerfile, Makefile, Karnataka pipeline outputs.
- Maharashtra: 35 districts, 3,870 public stations, 6 NH corridors audited, AHP CR 0.0074, Kendall tau 0.8925, Moran's I 0.4235.

**Problems found (fix in the priority order below):**
- P0-1. The district class mix is **identical in every district**. `e2w / total_ev = 0.62` for all 35 districts,
  and `class_data_origin` is `modelled` everywhere. The "vehicle-class-aware gap metric" (PDF innovation #2)
  therefore reduces to a constant multiple of total EVs.
- P0-2. Forecast backtest is not per-class. All six classes show the same MAPE (6.74), the same FY30 multipliers
  (2.6 / 1.8 / 2.99), and `e3w` and `e4w_personal` have identical stock (109,209). The ETS baseline (5.25) beats the selected logistic (6.74).
- P0-3. `05_ev_disaggregation.py` uses charger-derived features (`open_stations`, `tata_pub_stations`) to model
  EV demand. `open_stations` has permutation importance 1.14, far above the others. This is circular, because the gap score
  compares demand against those same chargers. CV MAPE is 53.01%.
- P0-4. Entity-resolution metrics are circular. `label_status = provisional_rule_seeded` and `label_origin = provisional_heuristic`.
  F1 0.954 is measured against rule-made labels. Only 19 of 3,964 stations are corroborated by more than one source.
  Tata benchmark recall is 51.2%.
- P0-5. Human files are blank: `data/interim/er_labels.csv` (`human_verified_match`) and `data/interim/spotcheck.csv`
  (`human_verified_*`).
- P1-1. Karnataka transfer test is weak. Its charger layer comes from the MHI PDF only (`sources = mhi_official_pdf` for all 3,977 rows).
  There is no OCM or OSM ingest and no entity resolution on it. At least one site name is garbled (`Dharwad Railway Metro Station (fffff)`).
  `logs/09_site_optimiser.log` shows Karnataka coverage changing between runs (29.2% then 9.3%) with no recorded parameter change.
- P1-2. API and UI appear Maharashtra-only. No `state` parameter in the routers and no Karnataka option in `frontend/index.html`.
- P1-3. Only 6 NH corridors are audited (Samruddhi, NH-53, NH-44, NH-65, NH-48, NH-60). The PDF promises "the national highway corridors passing through" Maharashtra.
  Some corridor geometry is a `modelled` spine fallback.
- P1-4. Ingestion covers MHI PDF, OCM (167 records) and OSM (91 records). BHEL, BEE and data.gov.in lists from PDF section 4.1 are not ingested.
- P1-5. Tests: 9 test functions. In a clean sandbox the API test class failed at startup (new PuLP rejected `cat=` in `LpVariable`).
  `requirements.txt` uses `>=` everywhere, so versions drift.
- P1-6. UI default theme is light (`:root, [data-theme="light"]`). The team's target is the dark navy glass-style mockup
  `EV_Infra_Map_India_Dashboard.png` (secondary reference: dark minimal NotifyHub landing page).
- P2-1. `docs/DEMO.md` says Kendall tau "exceeds 0.90" but `VALIDATION.md` reports 0.8925.
- P2-2. Repo hygiene: stray `111.zip` (old frontend copy), `__pycache__/` folders committed, legacy `EV_OOP_Project/` (incl. 8 MB PDF),
  absolute Windows paths inside logs, duplicate `frontend/offline_snapshot.json` and `snapshot/offline_snapshot.json`.
- P2-3. Missing deliverables: demo video, finale slide deck, one-page methodology/scalability handout for jury.

## TASKS (do in order; each has acceptance criteria)

### P0-1. Make the vehicle-class mix real, district by district
- Goal: district-level class shares that vary with evidence, not one global share.
- Try, in order:
  (a) VAHAN class-wise RTO or district export if present in `data/raw/` (check `EV_OOP_Project/Know Your RTO.pdf` for RTO to district mapping help).
  (b) If not obtainable offline, build a **documented, bounded** district class-mix model using only non-charger covariates
      (urbanisation, population density, NH km, night-lights, per-capita income proxy). Anchor the state total to the published
      state class shares and constrain each district share to a plausible band set in `parameters.yaml`.
  (c) Mark every such value `data_origin = modelled` and keep the state-level anchor visible in the UI.
- Acceptance: the e2w share has a non-zero spread across districts. Class totals still sum to the district's `total_ev`
  and to the state's anchored class totals. `docs/METHODOLOGY.md` states the assumption plainly. A test asserts the spread and the sums.

### P0-2. Per-class forecasting that is honest
- Fit each class on its own history. If only a total series exists, do not pretend: fit the total curve, apply class shares as
  a labelled assumption, and **remove per-class MAPE** from the docs and UI. Report one state-level MAPE.
- Select the model by backtest. If ETS or ARIMA beats logistic/Gompertz/Bass on FY25 to FY26, either select it for the near term
  or explain in `VALIDATION.md` why a saturating curve is still used for FY30.
- Acceptance: the backtest CSV has class-specific numbers or an explicit single-series flag. No two classes share identical stock unless the inputs are identical by construction (documented).

### P0-3. Remove circularity from EV disaggregation
- Drop charger-derived features (`open_stations`, `tata_pub_stations`, `open_chargers*`) from any model that predicts EV demand.
- Add a naive baseline (population-proportional split) and report CV against it with spatial GroupKFold.
  If GBM does not beat the baseline, use the baseline and say so.
- Acceptance: feature list contains no supply-side columns (test it). `disaggregation_cv_*.json` reports both model and baseline.

### P0-4. Entity-resolution evaluation that will survive a jury question
- Build `tools/label_pairs.py`: an active-learning sampler that picks ~250 uncertain pairs (stratified by distance and source pair)
  and writes `data/interim/er_labels_to_review.csv` with a side-by-side view and a small local HTML labelling page.
- Add `pipeline/02b_er_retrain.py`: if `human_verified_match` has at least 100 filled rows, retrain on human labels only,
  evaluate on a held-out human-labelled split, and write the metrics with `label_status = human_verified`.
  Otherwise keep reporting metrics as `provisional` in all docs and the UI.
- Investigate why only 19 of 3,964 stations are multi-source. Log whether OCM and OSM points are matching official ones
  (coordinate offsets, name patterns) and tune the blocking radius or normalisation if that is the cause. Report before and after.
- Acceptance: running the retrain script with an empty label file exits cleanly with a clear message.

### P0-5. Spot-check tooling
- Add `tools/ingest_spotcheck.py`: reads the filled `spotcheck.csv`, computes presence precision, operational rate and a per-city breakdown,
  and appends a section to `docs/VALIDATION.md`.
- Acceptance: with an empty file it prints "0 of 40 verified" and changes nothing.

### P1-1. Karnataka as a genuine second-state test
- Run OCM and OSM ingest for the Karnataka bounding box (respect rate limits and the env-var key), then entity resolution.
- Fix garbled names, make the optimiser deterministic (fixed seed, recorded parameters in the manifest), and re-run the full Karnataka pipeline.
- Acceptance: Karnataka sources include more than one provider. `VALIDATION.md` section 6 is regenerated from the run, not hand-edited.

### P1-2. State switcher across API and UI
- Add `?state=maharashtra|karnataka` to every router (default maharashtra) and a state selector in the UI header.
  The offline snapshot should include both states, or the selector must disable Karnataka offline with a tooltip.
- Acceptance: new API tests for both states. Switching state in the UI re-centres the map and reloads layers.

### P1-3. Complete the highway layer
- Build the Maharashtra NH list from OSM `ref=NH*` plus `NE-6` (Samruddhi). Audit every segment with the 2022 (25 km), 2024 (20 km)
  and 100 km heavy-duty thresholds. Mark any segment whose geometry is a fallback as `modelled`.
- Acceptance: the corridor table lists all NH segments with their source. The UI corridor layer, legend and summary update automatically.

### P1-4. Broaden official charger sources
- Add ingestion for any publicly downloadable BHEL, BEE or data.gov.in station list. For each, record URL, retrieval date and licence in `docs/DATA_CATALOGUE.md`.
- If a source needs login or is unavailable, record it under "unavailable, fallback used". Do not scrape CPO apps.
- Acceptance: the count reconciliation table in `VALIDATION.md` gains one row per new source with unit (station, charger or connector).

### P1-5. Reproducible environment and tests
- Pin versions in `requirements.txt` (generate `requirements.lock` from a clean venv) and make the PuLP usage version-safe or remove it if HiGHS via SciPy is the real solver.
- Add GitHub Actions: install, `unittest`, a smoke run of the API (`/api/health`, `/api/districts`).
- Acceptance: clean venv, install, tests all pass, including API tests.

### P1-6. UI redesign to the dark navy glass style
- Open `EV_Infra_Map_India_Dashboard.png` (if not in the repo, ask the user for it) and match it: deep navy background, translucent glass panels
  with blur, subtle borders, one accent colour, large readable KPI cards, a collapsible left control panel and a right insight panel.
- Keep every existing control and endpoint working. Keep `?demo=offline`. Keep provenance badges (Observed / Modelled / Synthetic) visible.
- Make dark the default with a light toggle. Check contrast and mobile width (at least 1280 and 390 px).
- Acceptance: Playwright screenshots at both sizes saved to `docs/screens/`, and no console errors.

### P2-1. Docs and consistency pass
- Replace every hand-typed number in `docs/*.md` and `DEMO.md` with values generated by the pipeline (extend `gen_params_doc.py` or add `gen_docs.py`).
- Fix the Kendall tau wording. Add a "Known limitations" section listing the modelled and synthetic parts and the provisional ER labels
  if still unverified.

### P2-2. Repo cleanup
- Delete `111.zip` and every `__pycache__/`. Add them to `.gitignore`. Move `EV_OOP_Project/` to `archive/` (or remove it if the user confirms).
- Strip absolute paths from the logging setup. Keep one copy of the offline snapshot (generate the other at build time).
- Scan the whole repo and git history for any API key. If a key was ever hardcoded, tell the user to **rotate it**.

### P2-3. Demo assets
- Write a Playwright script (`tools/record_demo.py`) that follows `docs/DEMO.md` steps and records a video plus screenshots.
- Generate a 10-slide finale deck (python-pptx): problem, data conflict and reconciliation, architecture, four lenses, forecast,
  optimiser, validation, Karnataka transfer, limitations and roadmap, team. Pull every number from the generated docs.
- Generate a one-page A4 PDF handout summarising method and scalability.

## FINAL VERIFICATION (run and paste the output)

```bash
python -m unittest discover -s tests -v
python -m pipeline.10_validation
python -m uvicorn backend.main:app --port 8000   # then curl /api/health and /api/districts?state=karnataka
```

Then deliver a short report with three parts:
1. What changed (one line per task, with commit hash).
2. Metrics before and after (class-share spread, per-class MAPE, disaggregation CV vs baseline, ER metrics and label status, corridor count, Karnataka sources).
3. **HUMAN TODO**: hand-label the ER pairs, fill the 40-row spot-check, record or approve the demo video, rotate the OCM key if it was ever exposed.
