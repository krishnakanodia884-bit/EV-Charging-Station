# EV Infra Map India

**Techfest 2026-27 · EV Infra & Green Mobility AI Challenge (Challenge 1) · Team Caffeine and Code (IIIT Nagpur)**

An open, definition-aware geospatial planning platform that integrates multi-source EV charging infrastructure (`OCM`, `OSM`, official `MHI/BEE` station lists), links it to `VAHAN` registrations segmented by vehicle class (`2W/3W/4W/Bus/Goods` via **PCDE**), scores districts and National Highway corridors across **4 analytical lenses** (`EPSG:32643`), projects FY2030 charger demand under 3 scenarios, and recommends optimal new sites via **Maximal Covering Location Problem (MCLP)** integer programming.

---

## 5-Minute Quick Start

### Option A: Local Python
```bash
pip install -r requirements.lock
playwright install chromium   # optional, for tools/record_demo.py
uvicorn backend.main:app --host 0.0.0.0 --port 8000
```
Open `http://localhost:8000/` (or `http://localhost:8000/?demo=offline` for zero-backend offline snapshot mode). Interactive API docs are at `http://localhost:8000/docs`.

### Option B: Docker
```bash
docker compose up --build
```

### Option C: Production Container Deploy (Render / Railway / Cloud Run)
Because the backend loads `geopandas`, `scipy` (HiGHS MILP), and precomputed `data/processed/` GeoParquet/GeoJSON layers into memory (`>= 1 GB RAM` recommended), deploy via the included `Dockerfile` rather than serverless functions:
- **Render (1-click Blueprint):** Push to GitHub and connect the repo — `render.yaml` configures Docker build (`requirements.lock`), `/api/health` check, and dynamic `$PORT`.
- **Railway / Google Cloud Run:** Deploy directly from `Dockerfile`; it reads `${PORT:-8000}` automatically and includes a built-in container `HEALTHCHECK`.

### Run Full Pipeline & Tests
```bash
make all
# or without make:
python -m unittest discover -s tests -p "test_*.py" -v
```

---

## Project Layout
- `config/parameters.yaml` — Single versioned source of truth for policy norms (`MoP 2022` & `2024`), vehicle-class PCDE weights, AHP pairwise matrix, diffusion scenarios, and MCLP parameters.
- `pipeline/` — Modular, idempotent scripts (`00_audit.py` through `11_export_snapshot.py`) supporting `--state maharashtra` and `--state karnataka`.
- `backend/` — Modular FastAPI server (`routers/`, `services/`, `schemas.py`).
- `frontend/index.html` — Interactive MapLibre GL dashboard with live AHP weights, norm toggles, NH corridor overlay, MCLP site optimiser, exports (`CSV`, `XLSX`, `GeoJSON`, `PDF`), copyable state/scenario links, and `?demo=offline` snapshot fallback.
- `docs/` — [Methodology & Known Limitations](docs/METHODOLOGY.md#6-known-limitations--provenance-disclosures), [Validation Report](docs/VALIDATION.md), [Jury Q&A Pack](docs/JURY_QA.md), [Data Audit](docs/DATA_AUDIT.md), [Data Catalogue](docs/DATA_CATALOGUE.md), [Parameters](docs/PARAMETERS.md), [Scalability](docs/SCALABILITY.md), [Demo Script](docs/DEMO.md).
- `snapshot/` — Frozen offline bundle (`offline_snapshot.json` + GeoJSONs).

---

## Hand-labelling in 30 minutes
To upgrade provisional ER metrics (`provisional_rule_seeded`) and field-verify stations:
1. Open `tools/er_reviewer.html` in a browser, label >= 100 uncertain pairs (`Match (1)` / `Not Match (0)`), and click **Export `er_labels.csv`** to save decisions straight into `data/interim/er_labels.csv` (`human_verified_match` column).
2. Retrain the ER classifier with:
   ```bash
   python -m pipeline.02b_er_retrain --state maharashtra
   ```
3. Verify `data/interim/spotcheck.csv` (40 stratified stations on CPO apps / Google Maps, filling `human_verified_on_cpo_or_gmaps` and `human_verified_operational`), then ingest results into `docs/VALIDATION.md` via:
   ```bash
   python -m tools.ingest_spotcheck
   ```

---

## Disclosures (Datasets & AI Tools)
- **Datasets Used:** VAHAN (MoRTH/Parivahan), Open Charge Map (`CC BY 4.0`), OpenStreetMap (`ODbL`), Ministry of Heavy Industries (`EV_PCS_Data_29277.pdf`), Tata Power EZ Charge (`validation benchmark only`, isolated), geoBoundaries ADM2 (`CC BY 4.0`), Ministry of Power / BEE / PM E-DRIVE / JMK Research / IESA parameters. All modelled or synthetic layers carry explicit `data_origin` tags and UI badges.
- **Reproducible views:** Dashboard URLs preserve the selected state, policy norm, forecast scenario, and AHP slider inputs; use **Copy scenario link** to share the current analysis.
- **AI Tools Used:** AI coding/research assistants were used for software scaffolding, pipeline refactoring, and documentation drafting; all methodology, assumptions, and analytical validations were reviewed and verified by the team.
