"""
Step 05: Vehicle-Class PCDE Weighting & Spatial EV Disaggregation (Non-Circular).

1. Derives district-varying vehicle-class fleet mix (2W, 3W, 4W personal, 4W fleet,
   e-Bus, e-Goods) when observed class-wise VAHAN counts are unavailable, using a
   bounded non-charger covariate model anchored to state fleet totals via RAS.
2. Converts class-wise EV counts into Public-Charging Demand Equivalents (PCDE)
   using config/parameters.yaml.
3. Evaluates GradientBoostingRegressor vs a naive urban-area proportional baseline
   under spatial GroupKFold CV using strictly non-charger context covariates.
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd
from sklearn.ensemble import GradientBoostingRegressor
from sklearn.inspection import permutation_importance
from sklearn.model_selection import GroupKFold

from pipeline.config import OUTPUTS_DIR, PROCESSED_DIR, load_parameters, setup_logger, update_manifest

FORBIDDEN_DISAGG_FEATURES = {
    "open_stations",
    "open_chargers",
    "open_fast_dc_stations",
    "effective_open_chargers",
    "tata_pub_stations",
    "tata_pub_connectors",
    "tata_operational_stations",
    "h3_res8_cells_covered",
    "h3_res7_cells_covered",
    "mean_confidence",
    "evs_per_effective_charger",
    "rto_count",
    "pure_ev",
    "plug_in_hybrid_ev",
    "total_ev",
    "state_ev_share_pct",
}


def compute_bounded_class_counts(
    gdf: pd.DataFrame,
    params: dict[str, Any],
    state_key: str,
) -> pd.DataFrame:
    """Allocate district vehicle-class counts via bounded non-charger covariates + RAS balancing."""
    classes_cfg = params["vehicle_classes"]["classes"]
    mix_cfg = params["class_mix_model"]
    cls_cols = list(classes_cfg.keys())
    share_key = "fleet_share_mh" if state_key == "maharashtra" else "fleet_share_ka"
    band = float(mix_cfg["max_deviation_band"])

    n = len(gdf)
    total_ev = gdf["total_ev"].to_numpy(dtype=float)
    state_total = float(total_ev.sum())

    # State-level integer target per class summing exactly to state_total
    raw_targets = np.array([state_total * float(classes_cfg[c][share_key]) for c in cls_cols], dtype=float)
    col_targets = np.floor(raw_targets).astype(int)
    rem = int(round(state_total)) - int(col_targets.sum())
    if rem != 0:
        order = np.argsort(-(raw_targets - col_targets))
        for idx in order[: abs(rem)]:
            col_targets[idx] += 1 if rem > 0 else -1

    # Non-charger district covariates centered to [-1, 1]
    area = np.maximum(gdf["area_km2"].to_numpy(dtype=float), 1.0)
    ev_dens_rank = pd.Series(total_ev / area).rank(pct=True).to_numpy() * 2.0 - 1.0
    if "urban_share_proxy" in gdf.columns:
        urb_share_rank = gdf["urban_share_proxy"].rank(pct=True).to_numpy() * 2.0 - 1.0
    else:
        urb_share_rank = ev_dens_rank
    if "rto_count" in gdf.columns:
        rto_rank = gdf["rto_count"].rank(pct=True).to_numpy() * 2.0 - 1.0
    else:
        rto_rank = ev_dens_rank

    uw = mix_cfg["urban_weights"]
    urban_idx = (
        float(uw["ev_density_rank"]) * ev_dens_rank
        + float(uw["urban_share_rank"]) * urb_share_rank
        + float(uw["rto_count_rank"]) * rto_rank
    )
    nh_dens = gdf.get("nh_corridor_km", pd.Series(np.zeros(n))).to_numpy(dtype=float) / np.sqrt(area)
    corridor_idx = pd.Series(nh_dens).rank(pct=True).to_numpy() * 2.0 - 1.0

    # Prior share matrix bounded to [base * (1 - band), base * (1 + band)]
    prior = np.zeros((n, len(cls_cols)), dtype=float)
    for j, c in enumerate(cls_cols):
        base = float(classes_cfg[c][share_key])
        u_el = float(mix_cfg["urban_elasticity"][c])
        h_el = float(mix_cfg["corridor_elasticity"][c])
        adj = base * (1.0 + u_el * urban_idx + h_el * corridor_idx)
        prior[:, j] = np.clip(adj, base * (1.0 - band), base * (1.0 + band))
    prior = prior / prior.sum(axis=1, keepdims=True)

    # Biproportional RAS scaling so row sums == total_ev and col sums == col_targets
    mat = prior * total_ev[:, None]
    for _ in range(30):
        cs = np.maximum(mat.sum(axis=0, keepdims=True), 1e-9)
        mat *= col_targets[None, :] / cs
        rs = np.maximum(mat.sum(axis=1, keepdims=True), 1e-9)
        mat *= total_ev[:, None] / rs

    # Reconcile integer counts exactly per district while respecting state anchors closely
    int_mat = np.floor(mat).astype(int)
    for i in range(n):
        diff = int(round(total_ev[i])) - int(int_mat[i].sum())
        if diff > 0:
            frac = mat[i] - int_mat[i]
            for j in np.argsort(-frac)[:diff]:
                int_mat[i, j] += 1
        elif diff < 0:
            frac = mat[i] - int_mat[i]
            for j in np.argsort(frac):
                if diff == 0:
                    break
                take = min(int(int_mat[i, j]), -diff)
                int_mat[i, j] -= take
                diff += take

    out = gdf.copy()
    for j, c in enumerate(cls_cols):
        out[c] = int_mat[:, j]
    return out


def run(state_key: str = "maharashtra") -> gpd.GeoDataFrame:
    logger = setup_logger("05_ev_disaggregation")
    params = load_parameters()
    seed = int(params["meta"]["random_seed"])
    classes_cfg = params["vehicle_classes"]["classes"]
    cls_cols = list(classes_cfg.keys())

    if state_key == "maharashtra":
        base_path = PROCESSED_DIR / "mh_district_baseline.parquet"
        ctx_path = PROCESSED_DIR / "district_context_maharashtra.parquet"
        out_pcde = PROCESSED_DIR / "mh_district_pcde.parquet"
    else:
        out_dir = PROCESSED_DIR / state_key
        base_path = out_dir / "ka_district_baseline.parquet"
        ctx_path = out_dir / f"district_context_{state_key}.parquet"
        out_pcde = out_dir / "ka_district_pcde.parquet"

    gdf = gpd.read_parquet(base_path).copy()
    ctx = pd.read_parquet(ctx_path)
    gdf = gdf.merge(ctx, on="district", how="left", suffixes=("", "_ctx"))
    if "urban_area_proxy_km2" not in gdf.columns:
        urban_cfg = params["urban_extent"]
        metro_kws = [k.lower() for k in urban_cfg["metro_keywords"]]
        ushare = np.where(
            gdf["district"].str.lower().apply(lambda s: any(kw in s for kw in metro_kws)),
            float(urban_cfg["proxy_urban_share_metro"]),
            float(urban_cfg["proxy_urban_share_default"]),
        )
        gdf["urban_share_proxy"] = np.round(ushare, 3)
        gdf["urban_area_proxy_km2"] = np.round(gdf["area_km2"].to_numpy(dtype=float) * ushare, 1)

    if str(gdf.get("class_data_origin", pd.Series(["modelled"])).iloc[0]) != "observed":
        gdf = compute_bounded_class_counts(gdf, params, state_key)
        gdf["class_data_origin"] = "modelled"

    # Reference 4W personal public kWh/day unit
    ref_4w = classes_cfg["e4w_personal"]
    ref_public_kwh = float(ref_4w["daily_energy_kwh"]) * float(ref_4w["public_charging_share"])

    total_public_kwh = np.zeros(len(gdf), dtype=float)
    pcde_total = np.zeros(len(gdf), dtype=float)
    for cls_key, spec in classes_cfg.items():
        daily_kwh = float(spec["daily_energy_kwh"])
        pub_share = float(spec["public_charging_share"])
        pub_kwh_ev = daily_kwh * pub_share
        pcde_weight = pub_kwh_ev / ref_public_kwh
        ev_vec = gdf[cls_key].to_numpy(dtype=float)
        gdf[f"pcde_{cls_key}"] = np.round(ev_vec * pcde_weight, 1)
        gdf[f"pcde_weight_{cls_key}"] = round(pcde_weight, 3)
        total_public_kwh += ev_vec * pub_kwh_ev
        pcde_total += ev_vec * pcde_weight

    gdf["public_energy_kwh_day"] = np.round(total_public_kwh, 1)
    gdf["pcde_total"] = np.round(pcde_total, 1)

    # Strictly non-circular, non-VAHAN, non-charger spatial context covariates only
    candidate_features = ["area_km2", "nh_corridor_km", "substation_proxy_count", "urban_area_proxy_km2"]
    feature_cols = [c for c in candidate_features if c in gdf.columns]
    assert not (set(feature_cols) & FORBIDDEN_DISAGG_FEATURES), f"Forbidden feature leakage detected: {set(feature_cols) & FORBIDDEN_DISAGG_FEATURES}"

    X = gdf[feature_cols].fillna(0.0).to_numpy(dtype=float)
    y_actual = gdf["pcde_total"].to_numpy(dtype=float)
    y_log = np.log1p(y_actual)
    urban_area = np.maximum(gdf["urban_area_proxy_km2"].to_numpy(dtype=float), 1.0)
    nh_km = np.maximum(gdf["nh_corridor_km"].to_numpy(dtype=float), 0.0) if "nh_corridor_km" in gdf.columns else np.zeros(len(gdf))

    n_splits = min(5, len(gdf))
    gkf = GroupKFold(n_splits=n_splits)
    oof_gbm_log = np.zeros_like(y_log)
    oof_base = np.zeros_like(y_actual)

    for tr_idx, va_idx in gkf.split(X, y_log, groups=gdf["district"]):
        model = GradientBoostingRegressor(n_estimators=60, max_depth=2, learning_rate=0.08, random_state=seed)
        model.fit(X[tr_idx], y_log[tr_idx])
        oof_gbm_log[va_idx] = model.predict(X[va_idx])

        # Composite spatial baseline: urban-area proportional + NH corridor km proportional (70/30 OOF share)
        tr_total = float(y_actual[tr_idx].sum())
        tr_urb_sum = max(float(urban_area[tr_idx].sum()), 1.0)
        tr_nh_sum = max(float(nh_km[tr_idx].sum()), 1.0)
        oof_base[va_idx] = tr_total * (0.70 * (urban_area[va_idx] / tr_urb_sum) + 0.30 * (nh_km[va_idx] / tr_nh_sum))

    y_hat_gbm = np.maximum(np.expm1(oof_gbm_log), 0.0)
    gbm_rmse = float(np.sqrt(np.mean((y_actual - y_hat_gbm) ** 2)))
    gbm_mape = float(np.mean(np.abs(y_actual - y_hat_gbm) / np.maximum(y_actual, 1.0)) * 100.0)

    base_rmse = float(np.sqrt(np.mean((y_actual - oof_base) ** 2)))
    base_mape = float(np.mean(np.abs(y_actual - oof_base) / np.maximum(y_actual, 1.0)) * 100.0)

    beats_baseline = (gbm_rmse < base_rmse) and (gbm_mape <= base_mape)
    selected_model = "GradientBoostingRegressor (exploratory non-VAHAN spatial GroupKFold CV)" if beats_baseline else "urban_plus_nh_proportional_baseline"
    selected_hat = y_hat_gbm if beats_baseline else oof_base

    full_model = GradientBoostingRegressor(n_estimators=60, max_depth=2, learning_rate=0.08, random_state=seed).fit(X, y_log)
    perm = permutation_importance(full_model, X, y_log, n_repeats=15, random_state=seed)
    importances = {col: round(float(val), 4) for col, val in zip(feature_cols, perm.importances_mean)}

    e2w_share = gdf["e2w"] / np.maximum(gdf["total_ev"], 1)
    gdf["pcde_modelled_hat"] = np.round(selected_hat, 1)
    gdf["pcde_computed_at"] = datetime.now(timezone.utc).isoformat()
    gdf.to_parquet(out_pcde, index=False)

    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    cv_report = {
        "state": state_key,
        "selected_model": selected_model,
        "model": selected_model,
        "exploratory_check_only": True,
        "gbm_beats_baseline": bool(beats_baseline),
        "feature_cols": feature_cols,
        "n_districts": int(len(gdf)),
        "n_splits": int(n_splits),
        "cv_rmse_pcde": round(gbm_rmse, 2),
        "cv_mape_pct": round(gbm_mape, 2),
        "baseline_name": "urban_area_plus_nh_km_proportional_split",
        "baseline_cv_rmse_pcde": round(base_rmse, 2),
        "baseline_cv_mape_pct": round(base_mape, 2),
        "permutation_importance": importances,
        "e2w_share_min": round(float(e2w_share.min()), 4),
        "e2w_share_max": round(float(e2w_share.max()), 4),
        "e2w_share_std": round(float(e2w_share.std()), 4),
        "class_data_origin": str(gdf["class_data_origin"].iloc[0]),
        "total_ev": int(gdf["total_ev"].sum()),
        "state_class_totals": {c: int(gdf[c].sum()) for c in cls_cols},
        "total_pcde_4w_equiv": round(float(gdf["pcde_total"].sum()), 1),
        "total_public_energy_kwh_day": round(float(gdf["public_energy_kwh_day"].sum()), 1),
    }
    cv_path = OUTPUTS_DIR / f"disaggregation_cv_{state_key}.json"
    cv_path.write_text(json.dumps(cv_report, indent=2), encoding="utf-8")

    update_manifest(f"05_ev_disaggregation_{state_key}", [base_path, ctx_path], [out_pcde, cv_path], cv_report)
    logger.info(
        "[%s] PCDE=%.1f | E2W share spread=%.3f..%.3f (std=%.4f) | GBM MAPE=%.1f%% vs Naive=%.1f%% -> selected=%s",
        state_key, cv_report["total_pcde_4w_equiv"], cv_report["e2w_share_min"], cv_report["e2w_share_max"],
        cv_report["e2w_share_std"], gbm_mape, base_mape, selected_model,
    )
    return gdf


def main() -> None:
    parser = argparse.ArgumentParser(description="Compute PCDE vehicle-class weights and non-circular spatial CV diagnostics.")
    parser.add_argument("--state", default="maharashtra", choices=["maharashtra", "karnataka"])
    args = parser.parse_args()
    run(args.state)


if __name__ == "__main__":
    main()
