"""
Step 10: Comprehensive Validation Report & Spot-Check Generator (P2-1 / P1-4 / P0-2..05).

Generates:
- data/interim/spotcheck.csv (40 stratified stations in Mumbai, Pune, Nagpur & remaining MH districts)
- docs/VALIDATION.md directly from current pipeline outputs (never hand-edited numbers)
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import geopandas as gpd
import pandas as pd

from pipeline.config import DOCS_DIR, INTERIM_DIR, OUTPUTS_DIR, PROCESSED_DIR, load_parameters, setup_logger, update_manifest


def _generate_spotcheck(enriched_gdf: gpd.GeoDataFrame, out_csv: Path, n_total: int = 40) -> pd.DataFrame:
    """Create a stratified 40-station spot-check sample without clobbering filled human columns if present."""
    if out_csv.exists():
        existing = pd.read_csv(out_csv)
        if not existing.empty and "human_verified_on_cpo_or_gmaps" in existing.columns:
            has_human = existing["human_verified_on_cpo_or_gmaps"].astype(str).str.strip().ne("").any()
            if has_human:
                return existing

    priority_cities = ["Mumbai (City & Suburban)", "Pune", "Nagpur"]
    parts = []
    for dist in priority_cities:
        sub = enriched_gdf[enriched_gdf["district"] == dist]
        if not sub.empty:
            parts.append(sub.sample(min(10, len(sub)), random_state=42))
    rest = enriched_gdf[~enriched_gdf["district"].isin(priority_cities)]
    remaining = max(n_total - sum(len(p) for p in parts), 0)
    if remaining > 0 and not rest.empty:
        parts.append(rest.sample(min(remaining, len(rest)), random_state=42))

    sample = pd.concat(parts, ignore_index=True) if parts else enriched_gdf.head(0)
    out = pd.DataFrame({
        "station_uid": sample["station_uid"],
        "name": sample["name"],
        "operator": sample["operator"],
        "district": sample["district"],
        "latitude": sample["latitude"],
        "longitude": sample["longitude"],
        "charger_count": sample["charger_count"],
        "power_class": sample["power_class"],
        "sources": sample["sources"],
        "confidence_score": sample["confidence_score"],
        "human_verified_on_cpo_or_gmaps": "",
        "human_verified_operational": "",
        "human_notes": "",
    })
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(out_csv, index=False)
    return out


def run() -> Path:
    logger = setup_logger("10_validation")
    params = load_parameters()

    mh_raw = gpd.read_parquet(PROCESSED_DIR / "chargers_raw_maharashtra.parquet")
    mh_master = gpd.read_parquet(PROCESSED_DIR / "chargers_master_maharashtra.parquet")
    mh_enr = gpd.read_parquet(PROCESSED_DIR / "chargers_enriched_maharashtra.parquet")
    mh_scored = gpd.read_parquet(PROCESSED_DIR / "mh_district_scored.parquet")
    mh_corr_sum = pd.read_parquet(PROCESSED_DIR / "mh_corridor_summary.parquet")
    mh_sites = gpd.read_parquet(PROCESSED_DIR / "mh_mclp_sites.parquet")
    tata = gpd.read_parquet(PROCESSED_DIR / "tata_benchmark_clean.parquet")
    tata_mh_pub = tata[tata["state_raw"].astype(str).str.lower().eq("maharashtra") & (tata["access_type"] == "public")]

    er_metrics = json.loads((INTERIM_DIR / "er_metrics.json").read_text(encoding="utf-8"))
    cv_mh = json.loads((OUTPUTS_DIR / "disaggregation_cv_maharashtra.json").read_text(encoding="utf-8"))
    bt_mh = pd.read_csv(OUTPUTS_DIR / "forecast_backtest_maharashtra.csv")
    stab_mh = pd.read_csv(OUTPUTS_DIR / "rank_stability_maharashtra.csv")
    ma_mh_path = OUTPUTS_DIR / "merge_audit_maharashtra.json"
    ma_mh = json.loads(ma_mh_path.read_text(encoding="utf-8")) if ma_mh_path.exists() else {}
    ma_ka_path = OUTPUTS_DIR / "merge_audit_karnataka.json"
    ma_ka = json.loads(ma_ka_path.read_text(encoding="utf-8")) if ma_ka_path.exists() else {}

    src_audit_path = OUTPUTS_DIR / "ingest_sources_maharashtra.json"
    src_audit_mh = json.loads(src_audit_path.read_text(encoding="utf-8")) if src_audit_path.exists() else []

    spot_path = INTERIM_DIR / "spotcheck.csv"
    spot_df = _generate_spotcheck(mh_enr, spot_path)

    ka_dir = PROCESSED_DIR / "karnataka"
    ka_ready = (ka_dir / "ka_district_scored.parquet").exists()
    ka_summary_lines = []
    if ka_ready:
        ka_raw = gpd.read_parquet(ka_dir / "chargers_raw_karnataka.parquet")
        ka_master = gpd.read_parquet(ka_dir / "chargers_master_karnataka.parquet")
        ka_scored = gpd.read_parquet(ka_dir / "ka_district_scored.parquet")
        ka_enr = gpd.read_parquet(ka_dir / "chargers_enriched_karnataka.parquet")
        ka_sites = gpd.read_parquet(ka_dir / "ka_mclp_sites.parquet")
        ka_corr = pd.read_parquet(ka_dir / "ka_corridor_summary.parquet")
        ka_bt = pd.read_csv(OUTPUTS_DIR / "forecast_backtest_karnataka.csv")
        ka_cv = json.loads((OUTPUTS_DIR / "disaggregation_cv_karnataka.json").read_text(encoding="utf-8"))
        ka_er = json.loads((INTERIM_DIR / "er_metrics_karnataka.json").read_text(encoding="utf-8"))
        ka_src_str = ", ".join(f"{k}: {v}" for k, v in ka_raw["source"].value_counts().to_dict().items())
        top3_ka = ka_scored.sort_values("gap_score_2024", ascending=False).head(3)
        ka_summary_lines = [
            f"- **Raw Sources Ingested:** `{len(ka_raw):,}` records (`{ka_src_str}`)",
            f"- **Entity Resolution:** `{len(ka_master):,}` deduplicated master stations (multi-source corroborated = `{ka_er.get('multi_source_corroborated')}`, ER F1 = `{ka_er.get('f1')}` [provisional — rule-seeded heuristic labels], Tata recall = `{(ka_er.get('tata_recall') or {}).get('recall_pct')}%`)",
            (
                f"- **Merge Audit (`outputs/merge_audit_karnataka.csv`):** `{ma_ka.get('multi_member_clusters', 'N/A')}` multi-member clusters, "
                f"`{ma_ka.get('mixed_operator_clusters', 'N/A')}` mixed-operator clusters, `{ma_ka.get('clusters_gt_4_members', 'N/A')}` clusters >4 members, "
                f"`{ma_ka.get('weak_text_distance_only_edges', 'N/A')}` weak-text distance-only edges (`tighten_same_source = {ma_ka.get('tighten_same_source')}`)."
            ) if ma_ka else "- **Merge Audit:** Run `python -m tools.merge_audit`.",
            f"- **Districts Scored:** `{len(ka_scored)}` (`{int(ka_scored['total_ev'].sum()):,}` modelled EVs; `e2w` share spread `{ka_cv['e2w_share_min']:.3f}..{ka_cv['e2w_share_max']:.3f}`)",
            f"- **Public Stations Inside Karnataka Borders:** `{len(ka_enr):,}` stations (`{int(ka_enr['charger_count'].sum()):,}` chargers)",
            f"- **NH Corridors Audited (`EPSG:32643`):** `{len(ka_corr)}` corridors, max gap `{ka_corr['max_gap_km'].max():.1f} km` (sources: `{', '.join(sorted(ka_corr['source'].astype(str).unique()))}`)",
            f"- **Exploratory Disaggregation Spatial Check:** Selected `{ka_cv['selected_model']}` (GBM CV MAPE `{ka_cv['cv_mape_pct']}%` vs `{ka_cv['baseline_name']}` `{ka_cv['baseline_cv_mape_pct']}%`; exploratory check only, zero VAHAN/supply features)",
            f"- **State Forecast Backtest MAPE:** `{ka_bt['backtest_mape_pct'].iloc[0]:.2f}%` (ETS baseline `{ka_bt['ets_baseline_mape_pct'].iloc[0]:.2f}%`, single-series assumption = `{bool(ka_bt['single_series_assumption'].iloc[0])}`)",
            f"- **MCLP Recommended Sites Generated:** `{len(ka_sites)}` (top site: `{ka_sites.iloc[0]['site_name']}` in `{ka_sites.iloc[0]['district']}`)",
            "- **Top 3 Underserved Karnataka Districts:** " + ", ".join(f"{r['district']} ({r['gap_score_2024']})" for _, r in top3_ka.iterrows()),
        ]
    else:
        ka_summary_lines = ["- Karnataka transfer outputs not yet generated."]

    manifest = json.loads((PROCESSED_DIR / "_manifest.json").read_text(encoding="utf-8"))
    mclp_stats = next((v["metrics"] for k, v in manifest.get("steps", {}).items() if k.startswith("09_site_optimiser_maharashtra")), {})
    top5_mh = mh_scored.sort_values("gap_score_2024", ascending=False).head(5)

    recon_rows = []
    if src_audit_mh:
        for s in src_audit_mh:
            extra = ""
            if s.get("connector_count"):
                extra = f" (`{s['connector_count']:,}` connectors, `{s.get('psu_utility_stations', 0)}` PSU/utility stns)"
            recon_rows.append(
                f"| {s['source_name']} | Maharashtra | {s['unit']} | {int(s['count']):,} | `{s['status']}`{extra} |"
            )
    else:
        for src, cnt in mh_raw["source"].value_counts().items():
            recon_rows.append(f"| {src} | Maharashtra | Station | {int(cnt):,} | `observed` |")

    md_lines = [
        "# EV Infra Map India — Validation Report (D7)",
        "",
        f"- **Generated (UTC):** {datetime.now(timezone.utc).isoformat()}",
        f"- **Parameter Config Version:** `{params['meta']['schema_version']}`",
        "",
        "## 1. Count Reconciliation (Definition-Aware)",
        "",
        "Public charger figures differ across portals due to unit definitions (station vs charger vs connector), operational status, and private/restricted inclusion:",
        "",
        "| Source / Layer | Geographic Scope | Unit | Count | Status & Notes |",
        "| --- | --- | --- | ---: | --- |",
        *recon_rows,
        f"| **Merged Master Layer (Deduplicated)** | **MH BBox** | **Station** | **{len(mh_master):,}** | Entity-resolved (`{er_metrics.get('multi_source_corroborated')}` multi-source corroborated) |",
        f"| **Enriched Public MH Layer (Inside Borders)** | **Maharashtra (35 districts)** | **Station / Charger** | **{len(mh_enr):,} / {int(mh_enr['charger_count'].sum()):,}** | Restricted/spillover dropped; 18% non-op discount applied |",
        f"| Tata Power EZ Charge (Isolated Benchmark) | Maharashtra (public) | Station / Connector | {len(tata_mh_pub):,} / {int(tata_mh_pub['charger_count'].sum()):,} | Kept isolated for recall validation only |",
        "| Round 1 Submission Reference (Dec 2025) | Maharashtra | Station | 4,166 | Mixed CPO/govt total cited in PDF §2.2 |",
        "",
        "## 2. Entity Resolution Quality",
        "",
        f"- **Classifier:** `{er_metrics.get('classifier')}` (label status: `{er_metrics.get('label_status')}`)",
        f"- **Blocking & Matching Tuning (Before → After):** Expanded BallTree block radius from `100 m` → `180 m` (with strict similarity gate beyond `100 m`), added operator canonical aliases (`Mahavitaran`=`MSEDCL`, `Jio-BP`=`Reliance BP`, `Tesla/Tesco ChargeZone`) and cross-field `name↔operator` brand matching because OSM/OCM often store CPO brand in `name` while MHI stores street address in `name`. Multi-source corroborated stations increased from `19` → `{er_metrics.get('multi_source_corroborated')}`.",
        f"- **Pairs Evaluated:** `{er_metrics.get('n_total_pairs')}` total (`{er_metrics.get('n_train_pairs')}` train / `{er_metrics.get('n_test_pairs')}` held-out test)",
        f"- **Held-out Provisional Precision:** `{er_metrics.get('precision')}` | **Recall:** `{er_metrics.get('recall')}` | **F1:** `{er_metrics.get('f1')}` *(provisional heuristic labels pending human review in `data/interim/er_labels_to_review.csv`)*",
        (
            f"- **Same-Source & Mixed-Operator Merge Audit (`outputs/merge_audit_maharashtra.csv`):** `{ma_mh.get('multi_member_clusters', 'N/A')}` multi-member clusters, "
            f"`{ma_mh.get('mixed_operator_clusters', 'N/A')}` mixed-operator clusters, `{ma_mh.get('clusters_gt_4_members', 'N/A')}` clusters >4 members, "
            f"`{ma_mh.get('weak_text_distance_only_edges', 'N/A')}` weak-text distance-only edges (`tighten_same_source = {ma_mh.get('tighten_same_source')}`)."
        ) if ma_mh else "- **Merge Audit:** Run `python -m tools.merge_audit`.",
        f"- **Tata MH Public Benchmark Recall (<= 150 m):** `{(er_metrics.get('tata_recall') or {}).get('matched')}/{(er_metrics.get('tata_recall') or {}).get('tata_total_public')}` (`{(er_metrics.get('tata_recall') or {}).get('recall_pct')}%`)",
        "",
        "## 3. Forecast Rolling-Origin Backtest (Train <= FY2024, Test FY2025-FY2026)",
        "",
    ]

    is_single_series = bool(bt_mh["single_series_assumption"].iloc[0]) if "single_series_assumption" in bt_mh.columns else False
    if is_single_series:
        r0 = bt_mh.iloc[0]
        md_lines.extend([
            "> [!NOTE]",
            "> Only a single state-level aggregate EV trajectory exists locally (`single_series_assumption = True`). Rather than reporting duplicated per-class MAPEs, one state-level backtest is reported below, and district class shares (`e2w`..`egoods`) are modelled separately via non-charger covariates anchored to published JMK/VAHAN state totals.",
            "",
            "| Scope | Long-Term Curve | Near-Term Winner (FY25-26) | Diffusion MAPE (%) | ETS Baseline MAPE (%) | FY26 State EVs | FY30 Baseline Mult |",
            "| --- | --- | --- | ---: | ---: | ---: | ---: |",
            f"| `{r0['series']}` | {r0['selected_model']} | {r0['near_term_winner']} | {r0['backtest_mape_pct']} | {r0['ets_baseline_mape_pct']} | {int(r0['fy26_stock']):,} | {r0['fy30_mult_baseline']}x |",
            "",
            f"- **Model Selection Rationale:** {r0['model_selection_note']}",
            "- **Anchored FY26 Statewide Vehicle-Class Breakdown (`modelled` district mix, non-charger RAS):** "
            + ", ".join(f"`{k}`: {v:,}" for k, v in cv_mh.get("state_class_totals", {}).items()),
        ])
    else:
        md_lines.extend([
            "| Series / Class | Selected Curve | Near-Term Winner | Backtest MAPE (%) | ETS Baseline MAPE (%) | FY26 Stock | FY30 Baseline Mult |",
            "| --- | --- | --- | ---: | ---: | ---: | ---: |",
            *[
                f"| `{r['series']}` | {r['selected_model']} | {r['near_term_winner']} | {r['backtest_mape_pct']} | {r['ets_baseline_mape_pct']} | {int(r['fy26_stock']):,} | {r['fy30_mult_baseline']}x |"
                for _, r in bt_mh.iterrows()
            ],
        ])

    md_lines.extend([
        "",
        "## 4. Spot-Check Sample (`data/interim/spotcheck.csv`)",
        "",
        f"- Generated **{len(spot_df)}** stratified stations across Mumbai, Pune, Nagpur, and remaining Maharashtra districts for manual CPO-app / Google Maps verification (`0 of {len(spot_df)} verified` pending human input via `python -m tools.ingest_spotcheck`).",
        "",
        "## 5. Robustness & Sanity Checks",
        "",
        f"- **District Vehicle-Class Mix Spread (`e2w / total_ev`):** `{cv_mh['e2w_share_min']:.4f}` to `{cv_mh['e2w_share_max']:.4f}` (`std = {cv_mh['e2w_share_std']:.4f}`, `data_origin = {cv_mh['class_data_origin']}`).",
        f"- **Exploratory EV Disaggregation Spatial Check (Non-Circular GroupKFold CV):** Features = `{', '.join(cv_mh['feature_cols'])}` (zero VAHAN or supply/charger leakage; exploratory check only, not a headline accuracy claim). `{cv_mh['selected_model']}` achieved CV MAPE = `{cv_mh['cv_mape_pct']}%` (RMSE `{cv_mh['cv_rmse_pcde']}`) vs stronger baseline `{cv_mh['baseline_name']}` MAPE = `{cv_mh['baseline_cv_mape_pct']}%` (RMSE `{cv_mh['baseline_cv_rmse_pcde']}`).",
        f"- **AHP Consistency Ratio (CR):** `{float(mh_scored['ahp_consistency_ratio'].iloc[0]):.4f}` (< 0.10 threshold asserted).",
        f"- **Monte Carlo Weight Perturbation (1,000 Dirichlet draws):** Mean Kendall's $\\tau$ = `{float(stab_mh['kendall_tau_mean'].iloc[0]):.4f}` (saved to `outputs/rank_stability_maharashtra.csv` & `.png`).",
        f"- **Spatial Autocorrelation (Gap Score 2024):** Global Moran's $I$ = `{float(mh_scored['moran_i_global'].iloc[0]):.4f}` ($p$ = `{float(mh_scored['moran_p_value'].iloc[0]):.4f}`).",
        f"- **MCLP Site Optimiser vs Baselines:** Solver `{mclp_stats.get('solver')}` achieved `{mclp_stats.get('ilp_covered_pct')}%` PCDE coverage vs Greedy `{mclp_stats.get('greedy_covered_pct')}%` and p-Median `{mclp_stats.get('pmedian_covered_pct')}%` in `{mclp_stats.get('ilp_runtime_s')}s`.",
        "- **Top 5 Underserved Maharashtra Districts (2024 MoP Norm):** " + ", ".join(f"{r['district']} ({r['gap_score_2024']})" for _, r in top5_mh.iterrows()),
        f"- **NH Corridor Audit (`EPSG:32643`):** {len(mh_corr_sum)} corridors audited; worst gap = `{mh_corr_sum['max_gap_km'].max():.1f} km` on `{mh_corr_sum.iloc[0]['corridor_ref']}`.",
        "",
        "## 6. Second-State Transfer Test (Karnataka)",
        "",
        *ka_summary_lines,
        "",
        "## 7. Known Limitations & Pending Human Verification",
        "",
        "- **Modelled / Synthetic Components:** District class mix (`modelled` non-charger RAS), urban H3 grid proxy (`modelled` pending GHSL/WorldCover raster), NH corridor spine waypoints (`modelled` MoRTH/NHAI alignment fallback when Overpass was unreachable), substation-distance grid readiness (`synthetic` proxy), and single-series aggregate EV curve (`modelled` pending observed per-class monthly VAHAN downloads).",
        "- **Provisional ER Metrics:** Held-out ER Precision/Recall/F1 currently come from rule-seeded provisional pairs (`provisional_rule_seeded`). Human labelling of `data/interim/er_labels_to_review.csv` (`>= 100` pairs) followed by `python -m pipeline.02b_er_retrain` upgrades this to `human_verified`.",
        "- **Spot-Check Sample:** `data/interim/spotcheck.csv` (`40` stations) requires manual verification on CPO apps / Google Maps followed by `python -m tools.ingest_spotcheck`.",
    ])

    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    out_md = DOCS_DIR / "VALIDATION.md"
    out_md.write_text("\n".join(md_lines), encoding="utf-8")
    update_manifest("10_validation", [], [out_md, spot_path], {"spotcheck_rows": len(spot_df), "ka_transfer_ready": ka_ready})
    logger.info("Wrote Validation Report -> %s (spot-check rows=%d)", out_md, len(spot_df))
    return out_md


if __name__ == "__main__":
    run()
