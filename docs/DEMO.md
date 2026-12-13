# EV Infra Map India — Live Demo Script, Q&A & Offline Contingency (D9, Auto-Synced)

## 1. 8-Minute Grand Finale Demo Walkthrough
1. **The Problem (0:00–1:00):** India's EV fleet is growing fast, yet charger counts conflict across MHI, OCM, OSM, and CPO portals due to unit definitions (station vs charger vs connector) and private/restricted access. Point out the explicit Provenance Badges (`Observed` / `Modelled` / `Synthetic`).
2. **Statewide Maharashtra Map (1:00–2:30):** Open `http://localhost:8000/`. Highlight all 35 districts aggregated from 58 VAHAN RTOs (`682,537` EVs) and `4,004` enriched public stations. Toggle **Master Chargers** vs **Tata Validation** to demonstrate strict benchmark isolation.
3. **Vehicle-Class PCDE & Live AHP Weights (2:30–4:00):** Inspect district class mix (`2W/3W/4W` variation) and adjust `Lens A` / `Lens C` AHP sliders to show live re-scoring (`< 50 ms`) and rank deltas (`CR = 0.0074`).
4. **One-Click Policy Norm Switch (4:00–5:00):** Toggle **MoP 2022 (`3×3 km`, `25 km NH`)** ↔ **MoP 2024 (`1×1 km`, `20 km NH`)**. Point to the **15 audited NH corridors** (`EPSG:32643`, worst gap `133.9 km` on `NE-6_Samruddhi`).
5. **Second-State Switcher (5:00–6:00):** Click **Karnataka** in the header state selector to load all `29` Karnataka ADM2 districts, Bengaluru/Mysuru/Hubballi metrics, and Karnataka's 10 NH corridors live.
6. **Analytics, Top 10/20/All & MCLP Optimiser (6:00–7:30):** Switch to **Analytics**, toggle **Top 10 / Top 20 / All**, run the **MCLP Site Optimiser** for `Pune`, inspect ranked candidate sites, and export `CSV` / `XLSX` / `PDF Report`.
7. **Offline Resilience (7:30–8:00):** Open `http://localhost:8000/?demo=offline` to demonstrate zero-internet multi-state operation from `snapshot/offline_snapshot.json`.

## 2. Offline Contingency Plan
- Open `http://localhost:8000/?demo=offline` or `frontend/index.html?demo=offline` directly.
- Client-side JS automatically loads `snapshot/offline_snapshot.json` (both **Maharashtra** and **Karnataka** bundled), computes AHP weights & norm toggles locally, and renders MapLibre or SVG vector fallback.

## 3. Jury Q&A Cheat-Sheet
- **Why not a simple EVs-per-charger ratio?** Because E2Ws (~62% statewide, varying across districts) mostly charge at home/swap; PCDE weights each vehicle class by `daily_kWh × public_charging_share`.
- **How stable are district rankings?** Across 1,000 Dirichlet Monte Carlo weight perturbations, mean Kendall's $\tau$ is **`0.8959`** (`outputs/rank_stability_maharashtra.csv`).
- **How is forecasting validated honestly?** With a single aggregate EV history offline (`single_series_assumption=True`), we report one state-level rolling-origin backtest (ETS MAPE `5.25%` vs Logistic `6.74%`) rather than duplicating fake per-class MAPEs.
- **What is synthetic/modelled?** Everything non-observed is tagged with `data_origin`: district class mix (`modelled`), urban extent proxy (`modelled`), NH spine fallback (`modelled`), diffusion forecast (`modelled`), and substation-distance grid readiness (`synthetic`).
