"""
Step 06: Four-Lens Gap Analysis (A, B, C, D), AHP Weighting, Monte Carlo Sensitivity & Spatial Hotspots.

Implements:
- Lens A: Class-weighted PCDE supply-demand ratio per functional charger (18% non-op + confidence weighted)
- Lens B: Urban H3 coverage compliance under MoP 2022 (3x3 km) & MoP 2024 (1x1 km)
- Lens C: National Highway corridor spacing audit in EPSG:32643 (25 km / 20 km / 100 km HDV)
- Lens D: Composite Gap Score (0-100) via percentile-normalised criteria & AHP eigenvector weights (CR < 0.10 asserted)
- Sensitivity: >= 1,000 Dirichlet Monte Carlo weight draws -> rank stability & Kendall's tau
- Hotspots: Queen-contiguity Global Moran's I & Local Getis-Ord Gi* z-scores
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import geopandas as gpd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy.stats import kendalltau
from shapely.ops import linemerge, substring, unary_union

from pipeline.config import OUTPUTS_DIR, PROCESSED_DIR, load_parameters, setup_logger, update_manifest

# Saaty Random Consistency Index (RI) for matrix sizes 1..10
SAATY_RI = {1: 0.0, 2: 0.0, 3: 0.58, 4: 0.90, 5: 1.12, 6: 1.24, 7: 1.32, 8: 1.41, 9: 1.45, 10: 1.49}


def compute_ahp_weights(matrix: list[list[float]], max_cr: float = 0.10) -> tuple[np.ndarray, float]:
    """Compute principal eigenvector weights from AHP pairwise matrix and assert CR < max_cr."""
    A = np.array(matrix, dtype=float)
    n = A.shape[0]
    eigvals, eigvecs = np.linalg.eig(A)
    max_idx = int(np.argmax(eigvals.real))
    lambda_max = float(eigvals[max_idx].real)
    vec = np.abs(eigvecs[:, max_idx].real)
    weights = vec / vec.sum()

    ci = (lambda_max - n) / max(n - 1, 1)
    ri = SAATY_RI.get(n, 1.49)
    cr = ci / ri if ri > 0 else 0.0
    assert cr < max_cr, f"AHP Consistency Ratio {cr:.4f} >= {max_cr}!"
    return weights, round(float(cr), 4)


def _merge_line(geom):
    if geom is None or geom.is_empty:
        return None
    if geom.geom_type == "LineString":
        return geom
    merged = linemerge(geom)
    if merged.geom_type == "LineString":
        return merged
    if merged.geom_type == "MultiLineString":
        return max(merged.geoms, key=lambda g: g.length)
    return None


def compute_corridor_lens_c(
    districts_gdf: gpd.GeoDataFrame,
    chargers_gdf: gpd.GeoDataFrame,
    corridors_gdf: gpd.GeoDataFrame,
    params: dict[str, Any],
) -> tuple[gpd.GeoDataFrame, pd.DataFrame, pd.DataFrame]:
    """Audit NH corridor consecutive charger spacing in EPSG:32643 and aggregate to districts."""
    utm = params["meta"]["crs_metric_west"]
    snap_m = float(params["optimiser"]["corridor_snap_buffer_m"])
    norm_2022_km = float(params["norms"]["mop_2022"]["corridor_spacing_km"])
    norm_2024_km = float(params["norms"]["mop_2024"]["corridor_spacing_km"])
    hdv_km = float(params["norms"]["mop_2024"]["hdv_corridor_spacing_km"])

    dist_utm = districts_gdf[["district", "geometry"]].to_crs(utm)
    state_border = unary_union(dist_utm.geometry)
    chg_utm = chargers_gdf[chargers_gdf["status_norm"] != "non_operational"].to_crs(utm)
    corr_utm = corridors_gdf.to_crs(utm)

    if "source" not in corr_utm.columns:
        corr_utm["source"] = np.where(corr_utm["data_origin"].eq("observed"), "osm_overpass", "morth_nhai_waypoint_fallback")

    grouped = corr_utm.groupby("corridor_ref", as_index=False).agg(
        corridor_name=("corridor_name", "first"),
        source=("source", "first"),
        data_origin=("data_origin", "first"),
        geometry=("geometry", lambda s: unary_union(list(s)).intersection(state_border)),
    )

    seg_rows: list[dict[str, Any]] = []
    sum_rows: list[dict[str, Any]] = []
    audited_at = datetime.now(timezone.utc).isoformat()

    for _, row in grouped.iterrows():
        line = _merge_line(row["geometry"])
        if line is None or line.length < 1000.0:
            continue
        total_km = line.length / 1000.0
        snapped = chg_utm[chg_utm.geometry.distance(line) <= snap_m]

        measures = sorted({0.0, round(line.length, 2), *[round(float(line.project(pt)), 2) for pt in snapped.geometry]})
        cleaned: list[float] = [measures[0]]
        for m in measures[1:]:
            if m - cleaned[-1] >= 250.0 or m == measures[-1]:
                cleaned.append(m)
        if len(cleaned) < 2:
            cleaned = [0.0, round(line.length, 2)]

        gaps: list[float] = []
        for idx in range(len(cleaned) - 1):
            s_m, e_m = cleaned[idx], cleaned[idx + 1]
            gap_km = round((e_m - s_m) / 1000.0, 2)
            if gap_km <= 0.05:
                continue
            gaps.append(gap_km)
            v25 = gap_km > norm_2022_km
            v20 = gap_km > norm_2024_km
            v100 = gap_km > hdv_km
            seg_rows.append({
                "corridor_ref": row["corridor_ref"],
                "corridor_name": row["corridor_name"],
                "segment_id": f"{row['corridor_ref']}_seg_{idx + 1:03d}",
                "start_km": round(s_m / 1000.0, 2),
                "end_km": round(e_m / 1000.0, 2),
                "gap_km": gap_km,
                "violates_mop_2022_25km": v25,
                "violates_mop_2024_20km": v20,
                "violates_hdv_100km": v100,
                "severity": "critical_gt_25km" if v25 else ("warning_20_to_25km" if v20 else "compliant_le_20km"),
                "snapped_stations": int(len(snapped)),
                "source": row["source"],
                "data_origin": row["data_origin"],
                "crs_audited": utm,
                "audited_at": audited_at,
                "geometry": substring(line, s_m, e_m),
            })

        comp_2022 = sum(g for g in gaps if g <= norm_2022_km)
        comp_2024 = sum(g for g in gaps if g <= norm_2024_km)
        sum_rows.append({
            "corridor_ref": row["corridor_ref"],
            "corridor_name": row["corridor_name"],
            "length_km": round(total_km, 1),
            "snapped_open_stations": int(len(snapped)),
            "max_gap_km": round(max(gaps) if gaps else total_km, 2),
            "mean_gap_km": round(sum(gaps) / max(len(gaps), 1), 2),
            "gaps_gt_25km": int(sum(g > norm_2022_km for g in gaps)),
            "gaps_gt_20km": int(sum(g > norm_2024_km for g in gaps)),
            "gaps_gt_100km": int(sum(g > hdv_km for g in gaps)),
            "compliance_2022_pct": round(comp_2022 / max(total_km, 1e-6) * 100.0, 1),
            "compliance_2024_pct": round(comp_2024 / max(total_km, 1e-6) * 100.0, 1),
            "source": row["source"],
            "data_origin": row["data_origin"],
        })

    gaps_utm = gpd.GeoDataFrame(seg_rows, crs=utm)
    summary_df = pd.DataFrame(sum_rows).sort_values("max_gap_km", ascending=False).reset_index(drop=True)

    # Intersect gap segments with districts to assign district-level Lens C metrics
    dist_c_rows = []
    for _, drow in dist_utm.iterrows():
        hits = gaps_utm[gaps_utm.geometry.intersects(drow.geometry)]
        if hits.empty:
            dist_c_rows.append({
                "district": drow["district"],
                "corridor_total_km": 0.0,
                "corridor_non_compliant_2022_pct": 0.0,
                "corridor_non_compliant_2024_pct": 0.0,
                "corridor_longest_gap_km": 0.0,
            })
        else:
            inter_lens = hits.geometry.intersection(drow.geometry).length / 1000.0
            tot_km = float(inter_lens.sum())
            nc22 = float(inter_lens[hits["violates_mop_2022_25km"]].sum())
            nc24 = float(inter_lens[hits["violates_mop_2024_20km"]].sum())
            dist_c_rows.append({
                "district": drow["district"],
                "corridor_total_km": round(tot_km, 1),
                "corridor_non_compliant_2022_pct": round(nc22 / max(tot_km, 1e-6) * 100.0, 1),
                "corridor_non_compliant_2024_pct": round(nc24 / max(tot_km, 1e-6) * 100.0, 1),
                "corridor_longest_gap_km": round(float(hits["gap_km"].max()), 2),
            })

    return gaps_utm.to_crs("EPSG:4326"), summary_df, pd.DataFrame(dist_c_rows)


def compute_spatial_autocorrelation(gdf: gpd.GeoDataFrame, score_col: str, seed: int = 42) -> tuple[float, float, pd.Series, pd.Series]:
    """Compute Global Moran's I (with permutation p-value) and Local Getis-Ord Gi* z-scores."""
    n = len(gdf)
    geoms = list(gdf.geometry)
    W = np.zeros((n, n), dtype=float)
    for i in range(n):
        for j in range(i + 1, n):
            if geoms[i].touches(geoms[j]) or geoms[i].intersects(geoms[j]):
                W[i, j] = 1.0
                W[j, i] = 1.0

    # Fallback nearest neighbor if any island polygon has 0 neighbors
    cents = gdf.to_crs("EPSG:32643").geometry.centroid
    for i in range(n):
        if W[i].sum() == 0:
            dists = [cents.iloc[i].distance(cents.iloc[j]) if j != i else 1e18 for j in range(n)]
            nn = int(np.argmin(dists))
            W[i, nn] = 1.0
            W[nn, i] = 1.0

    # Row-standardized W for Moran's I
    row_sums = W.sum(axis=1, keepdims=True)
    W_std = W / np.maximum(row_sums, 1.0)
    x = gdf[score_col].to_numpy(dtype=float)
    z = x - x.mean()
    denom = float(np.sum(z ** 2))
    moran_i = float((n / W_std.sum()) * (z @ W_std @ z) / max(denom, 1e-9))

    rng = np.random.default_rng(seed)
    perm_vals = np.empty(499, dtype=float)
    for k in range(499):
        zp = rng.permutation(z)
        perm_vals[k] = (n / W_std.sum()) * (zp @ W_std @ zp) / max(denom, 1e-9)
    p_val = float((np.sum(np.abs(perm_vals) >= abs(moran_i)) + 1) / 500.0)

    # Local Getis-Ord Gi* (including self W_ii = 1)
    W_star = W.copy()
    np.fill_diagonal(W_star, 1.0)
    x_mean = float(x.mean())
    s_std = float(np.sqrt(np.mean((x - x_mean) ** 2)))
    gi_z = np.zeros(n, dtype=float)
    for i in range(n):
        wi = W_star[i]
        sum_w = float(wi.sum())
        sum_w2 = float(np.sum(wi ** 2))
        num = float(np.sum(wi * x) - x_mean * sum_w)
        den = s_std * np.sqrt(max((n * sum_w2 - sum_w ** 2) / max(n - 1, 1), 1e-9))
        gi_z[i] = num / max(den, 1e-9)

    labels = []
    for val in gi_z:
        if val >= 1.96:
            labels.append("Hotspot (95% CI)")
        elif val <= -1.96:
            labels.append("Coldspot (95% CI)")
        else:
            labels.append("Not Significant")

    return round(moran_i, 4), round(p_val, 4), pd.Series(np.round(gi_z, 3)), pd.Series(labels)


def run_sensitivity_mc(
    criteria_matrix: np.ndarray,
    ahp_weights: np.ndarray,
    districts: list[str],
    n_draws: int,
    concentration: float,
    seed: int,
    out_csv: Path,
    out_png: Path,
) -> float:
    """Monte Carlo Dirichlet weight perturbation -> rank stability & Kendall's tau."""
    rng = np.random.default_rng(seed)
    base_scores = criteria_matrix @ ahp_weights
    base_ranks = pd.Series(base_scores).rank(ascending=False, method="min").to_numpy()

    alpha = np.maximum(ahp_weights * concentration, 0.5)
    draws = rng.dirichlet(alpha, size=n_draws)
    sim_scores = criteria_matrix @ draws.T  # (n_districts, n_draws)
    sim_ranks = np.apply_along_axis(lambda col: pd.Series(col).rank(ascending=False, method="min").to_numpy(), 0, sim_scores)

    taus = [float(kendalltau(base_ranks, sim_ranks[:, d]).statistic) for d in range(n_draws)]
    mean_tau = round(float(np.nanmean(taus)), 4)

    stab_df = pd.DataFrame({
        "district": districts,
        "default_ahp_rank": base_ranks.astype(int),
        "mean_mc_rank": np.round(sim_ranks.mean(axis=1), 2),
        "rank_p05": np.percentile(sim_ranks, 5, axis=1).round(1),
        "rank_p95": np.percentile(sim_ranks, 95, axis=1).round(1),
        "rank_std": np.round(sim_ranks.std(axis=1), 2),
        "kendall_tau_mean": mean_tau,
    }).sort_values("default_ahp_rank")
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    stab_df.to_csv(out_csv, index=False)

    top15 = stab_df.head(15).iloc[::-1]
    fig, ax = plt.subplots(figsize=(8.5, 5.5))
    ax.errorbar(
        top15["mean_mc_rank"],
        range(len(top15)),
        xerr=[
            np.maximum(top15["mean_mc_rank"] - top15["rank_p05"], 0.0),
            np.maximum(top15["rank_p95"] - top15["mean_mc_rank"], 0.0),
        ],
        fmt="o",
        color="#0284c7",
        ecolor="#94a3b8",
        capsize=3,
    )
    ax.set_yticks(range(len(top15)))
    ax.set_yticklabels(top15["district"])
    ax.set_xlabel("Gap Rank (1 = Highest Priority; 90% MC Interval)")
    ax.set_title(f"AHP Weight Sensitivity (n={n_draws} Dirichlet draws, Kendall tau={mean_tau:.3f})")
    ax.grid(axis="x", alpha=0.3)
    plt.tight_layout()
    fig.savefig(out_png, dpi=150)
    plt.close(fig)
    return mean_tau


def run(state_key: str = "maharashtra") -> gpd.GeoDataFrame:
    logger = setup_logger("06_gap_lenses")
    params = load_parameters()
    seed = int(params["meta"]["random_seed"])
    non_op = float(params["supply"]["non_operational_share"]["value"])
    cap_max = int(params["supply"]["winsorise_max_chargers_per_station"]["value"])
    ahp_weights, ahp_cr = compute_ahp_weights(params["ahp"]["pairwise_matrix"], float(params["ahp"]["max_consistency_ratio"]))

    if state_key == "maharashtra":
        out_dir = PROCESSED_DIR
        pcde_path = PROCESSED_DIR / "mh_district_pcde.parquet"
        chg_path = PROCESSED_DIR / "chargers_enriched_maharashtra.parquet"
        corr_path = PROCESSED_DIR / "nh_corridors_maharashtra.parquet"
        out_scored_pq = PROCESSED_DIR / "mh_district_scored.parquet"
        out_scored_gj = PROCESSED_DIR / "mh_district_scored.geojson"
        out_gaps_pq = PROCESSED_DIR / "mh_corridor_gaps.parquet"
        out_gaps_gj = PROCESSED_DIR / "mh_corridor_gaps.geojson"
        out_corr_sum = PROCESSED_DIR / "mh_corridor_summary.parquet"
    else:
        out_dir = PROCESSED_DIR / state_key
        pcde_path = out_dir / "ka_district_pcde.parquet"
        chg_path = out_dir / f"chargers_enriched_{state_key}.parquet"
        corr_path = out_dir / f"nh_corridors_{state_key}.parquet"
        out_scored_pq = out_dir / "ka_district_scored.parquet"
        out_scored_gj = out_dir / "ka_district_scored.geojson"
        out_gaps_pq = out_dir / "ka_corridor_gaps.parquet"
        out_gaps_gj = out_dir / "ka_corridor_gaps.geojson"
        out_corr_sum = out_dir / "ka_corridor_summary.parquet"

    gdf = gpd.read_parquet(pcde_path).copy()
    chargers = gpd.read_parquet(chg_path).copy()
    corridors = gpd.read_parquet(corr_path).copy()

    # Lens A: functional supply = winsorised chargers * (1 - 0.18) * confidence factor
    gdf["open_chargers_clean"] = np.minimum(gdf["open_chargers"], np.maximum(gdf["open_stations"], 1) * cap_max)
    conf_factor = gdf["mean_confidence"].fillna(0.65).clip(0.35, 1.0)
    gdf["effective_chargers"] = np.round(gdf["open_chargers_clean"] * (1.0 - non_op) * conf_factor, 2)
    gdf["demand_pressure_raw"] = np.round(gdf["pcde_total"] / (gdf["effective_chargers"] + 0.5), 2)
    gdf["lens_a_score"] = (gdf["demand_pressure_raw"].rank(pct=True) * 100.0).round(2)

    # Lens B: Urban coverage compliance under MoP 2022 (3x3 km) and MoP 2024 (1x1 km)
    urban_cfg = params["urban_extent"]
    metro_kws = [k.lower() for k in urban_cfg["metro_keywords"]]
    urban_share = np.where(
        gdf["district"].str.lower().apply(lambda s: any(kw in s for kw in metro_kws)),
        float(urban_cfg["proxy_urban_share_metro"]),
        float(urban_cfg["proxy_urban_share_default"]),
    )
    gdf["urban_area_proxy_km2"] = (gdf["area_km2"] * urban_share).round(1)
    target_2022 = np.maximum((gdf["urban_area_proxy_km2"] / 9.0).round(), 1)
    target_2024 = np.maximum((gdf["urban_area_proxy_km2"] / 1.0).round(), 1)
    gdf["compliance_2022_pct"] = (np.minimum(gdf["h3_res7_cells_covered"] / target_2022, 1.0) * 100.0).round(2)
    gdf["compliance_2024_pct"] = (np.minimum(gdf["h3_res8_cells_covered"] / target_2024, 1.0) * 100.0).round(2)
    gdf["lens_b_2022_score"] = ((100.0 - gdf["compliance_2022_pct"]).rank(pct=True) * 100.0).round(2)
    gdf["lens_b_2024_score"] = ((100.0 - gdf["compliance_2024_pct"]).rank(pct=True) * 100.0).round(2)

    # Lens C: National Highway corridor compliance (EPSG:32643)
    gaps_gdf, corr_summary, dist_c_df = compute_corridor_lens_c(gdf, chargers, corridors, params)
    gaps_gdf.to_parquet(out_gaps_pq, index=False)
    gaps_gdf.to_file(out_gaps_gj, driver="GeoJSON")
    corr_summary.to_parquet(out_corr_sum, index=False)

    gdf = gdf.merge(dist_c_df, on="district", how="left")
    gdf["lens_c_2022_score"] = (
        (0.6 * gdf["corridor_non_compliant_2022_pct"] + 0.4 * gdf["corridor_longest_gap_km"]).rank(pct=True) * 100.0
    ).round(2)
    gdf["lens_c_2024_score"] = (
        (0.6 * gdf["corridor_non_compliant_2024_pct"] + 0.4 * gdf["corridor_longest_gap_km"]).rank(pct=True) * 100.0
    ).round(2)

    # Exposure, Population/Urbanisation & Grid Readiness (all percentile-normalised 0-100)
    gdf["ev_density_per_km2"] = (gdf["total_ev"] / np.maximum(gdf["area_km2"], 1.0)).round(2)
    gdf["exposure_traffic_score"] = (
        (0.5 * gdf["nh_corridor_km"].rank(pct=True) + 0.5 * gdf["ev_density_per_km2"].rank(pct=True)) * 100.0
    ).round(2)
    gdf["population_urban_score"] = (
        (0.6 * gdf["total_ev"].rank(pct=True) + 0.4 * gdf["urban_area_proxy_km2"].rank(pct=True)) * 100.0
    ).round(2)
    gdf["grid_readiness_gap_score"] = ((100.0 - gdf["grid_readiness_proxy"]).rank(pct=True) * 100.0).round(2)

    # Legacy alias columns kept for backward compatibility
    gdf["demand_scale_score"] = (gdf["total_ev"].rank(pct=True) * 100.0).round(2)
    gdf["density_exposure_score"] = (gdf["ev_density_per_km2"].rank(pct=True) * 100.0).round(2)

    # Lens D: AHP Composite Gap Score (0-100)
    crit_2022 = gdf[["lens_a_score", "lens_b_2022_score", "lens_c_2022_score", "exposure_traffic_score", "population_urban_score", "grid_readiness_gap_score"]].to_numpy(dtype=float)
    crit_2024 = gdf[["lens_a_score", "lens_b_2024_score", "lens_c_2024_score", "exposure_traffic_score", "population_urban_score", "grid_readiness_gap_score"]].to_numpy(dtype=float)

    gdf["gap_score_2022"] = np.round(crit_2022 @ ahp_weights, 2)
    gdf["gap_score_2024"] = np.round(crit_2024 @ ahp_weights, 2)
    gdf["gap_rank_2022"] = gdf["gap_score_2022"].rank(ascending=False, method="min").astype(int)
    gdf["gap_rank_2024"] = gdf["gap_score_2024"].rank(ascending=False, method="min").astype(int)
    gdf["ahp_consistency_ratio"] = ahp_cr
    gdf["urban_norm_origin"] = "modelled"

    # Monte Carlo rank sensitivity
    mean_tau = run_sensitivity_mc(
        crit_2024,
        ahp_weights,
        gdf["district"].tolist(),
        int(params["sensitivity"]["monte_carlo_draws"]),
        float(params["sensitivity"]["dirichlet_concentration"]),
        seed,
        OUTPUTS_DIR / f"rank_stability_{state_key}.csv",
        OUTPUTS_DIR / f"rank_stability_{state_key}.png",
    )

    # Spatial autocorrelation & Getis-Ord Gi* hotspots
    moran_i, moran_p, gi_z, hotspot_lbl = compute_spatial_autocorrelation(gdf, "gap_score_2024", seed=seed)
    gdf["moran_i_global"] = moran_i
    gdf["moran_p_value"] = moran_p
    gdf["getis_ord_gi_z"] = gi_z.to_numpy()
    gdf["hotspot_cluster"] = hotspot_lbl.to_numpy()

    gdf.to_parquet(out_scored_pq, index=False)
    web_gdf = gdf.copy()
    web_gdf["geometry"] = web_gdf.geometry.simplify(0.002, preserve_topology=True)
    web_gdf.to_file(out_scored_gj, driver="GeoJSON")

    update_manifest(
        f"06_gap_lenses_{state_key}",
        [pcde_path, chg_path, corr_path],
        [out_scored_pq, out_scored_gj, out_gaps_pq, out_gaps_gj, out_corr_sum],
        {
            "districts": int(len(gdf)),
            "ahp_weights": [round(float(w), 4) for w in ahp_weights],
            "ahp_cr": ahp_cr,
            "kendall_tau_mc": mean_tau,
            "moran_i": moran_i,
            "moran_p": moran_p,
            "corridor_segments": int(len(gaps_gdf)),
        },
    )
    logger.info(
        "[%s] Scored %d districts | AHP CR=%.4f (<0.10) | MC tau=%.3f | Moran I=%.3f (p=%.3f) | NH segments=%d",
        state_key, len(gdf), ahp_cr, mean_tau, moran_i, moran_p, len(gaps_gdf)
    )
    return gdf


def main() -> None:
    parser = argparse.ArgumentParser(description="Run 4-lens gap analysis, AHP, sensitivity, and hotspots.")
    parser.add_argument("--state", default="maharashtra", choices=["maharashtra", "karnataka"])
    args = parser.parse_args()
    run(args.state)


if __name__ == "__main__":
    main()
