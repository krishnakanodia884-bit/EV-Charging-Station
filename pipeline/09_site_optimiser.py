"""
Step 09: Maximal Covering Location Problem (MCLP) Site Optimiser + Greedy & p-Median Baselines.

Selects ranked PM E-DRIVE priority candidate sites over H3 demand cells subject
to a site-budget cap and a grid-readiness constraint (distance to nearest
substation; synthetic proxy flagged). Uses PuLP (CBC) when installed, or SciPy's
exact HiGHS MILP solver (`scipy.optimize.milp`), and benchmarks against Greedy
and p-Median baselines.
"""

from __future__ import annotations

import argparse
import functools
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import geopandas as gpd
import h3
import numpy as np
import pandas as pd
from scipy import sparse
from scipy.optimize import Bounds, LinearConstraint, milp
from sklearn.neighbors import BallTree

from pipeline.config import OUTPUTS_DIR, PROCESSED_DIR, load_parameters, setup_logger, update_manifest

EARTH_RADIUS_KM = 6371.0


def _solve_mclp_ilp(
    demand_weights: np.ndarray,
    cov_matrix: np.ndarray,
    budget: int,
    district_indices: dict[str, list[int]],
    max_per_district: int,
) -> tuple[list[int], list[int], str]:
    """Solve exact MCLP ILP using SciPy's in-process HiGHS MILP solver."""
    n_demand, n_cand = cov_matrix.shape
    budget = min(budget, n_cand)

    # SciPy HiGHS exact MILP: only create y_i variables for demand cells that have >= 1 neighbor
    coverable = [i for i in range(n_demand) if np.any(cov_matrix[i] > 0)]
    n_cov = len(coverable)
    n_vars = n_cand + n_cov
    c = np.concatenate([np.zeros(n_cand), -demand_weights[coverable]])  # minimize -sum(d_i y_i)
    integrality = np.ones(n_vars, dtype=int)
    bounds = Bounds(lb=np.zeros(n_vars), ub=np.ones(n_vars))

    rows, cols, vals = [], [], []
    ub_list: list[float] = []
    lb_list: list[float] = []
    r_idx = 0

    # Budget constraint: sum(x) <= budget
    for j in range(n_cand):
        rows.append(r_idx)
        cols.append(j)
        vals.append(1.0)
    lb_list.append(-np.inf)
    ub_list.append(float(budget))
    r_idx += 1

    # Coverage linking: y_k - sum_{j in N(i)} x_j <= 0
    for k_idx, i in enumerate(coverable):
        nbrs = np.where(cov_matrix[i] > 0)[0]
        rows.append(r_idx)
        cols.append(n_cand + k_idx)
        vals.append(1.0)
        for j in nbrs:
            rows.append(r_idx)
            cols.append(int(j))
            vals.append(-1.0)
        lb_list.append(-np.inf)
        ub_list.append(0.0)
        r_idx += 1

    # District cap constraints
    for idxs in district_indices.values():
        if len(idxs) > max_per_district:
            for j in idxs:
                rows.append(r_idx)
                cols.append(j)
                vals.append(1.0)
            lb_list.append(-np.inf)
            ub_list.append(float(max_per_district))
            r_idx += 1

    A = sparse.csc_matrix((vals, (rows, cols)), shape=(r_idx, n_vars))
    res = milp(c=c, integrality=integrality, bounds=bounds, constraints=LinearConstraint(A, lb_list, ub_list))
    if not res.success:
        raise RuntimeError(f"MILP solver failed: {res.message}")
    sol = np.round(res.x).astype(int)
    sel_x = [j for j in range(n_cand) if sol[j] == 1]
    cov_y = [coverable[k_idx] for k_idx in range(n_cov) if sol[n_cand + k_idx] == 1]
    return sel_x, cov_y, "SciPy-HiGHS-MILP"


def _solve_greedy(demand_weights: np.ndarray, cov_matrix: np.ndarray, budget: int, cand_districts: list[str], max_per_district: int) -> tuple[list[int], float]:
    n_demand, n_cand = cov_matrix.shape
    covered = np.zeros(n_demand, dtype=bool)
    selected: list[int] = []
    dist_counts: dict[str, int] = {}

    for _ in range(min(budget, n_cand)):
        best_j = -1
        best_gain = -1.0
        uncov_w = np.where(~covered, demand_weights, 0.0)
        gains = cov_matrix.T @ uncov_w
        for j in np.argsort(-gains):
            if j in selected:
                continue
            d = cand_districts[int(j)]
            if dist_counts.get(d, 0) >= max_per_district:
                continue
            best_j = int(j)
            best_gain = float(gains[best_j])
            break
        if best_j < 0 or best_gain <= 0:
            break
        selected.append(best_j)
        dist_counts[cand_districts[best_j]] = dist_counts.get(cand_districts[best_j], 0) + 1
        covered |= cov_matrix[:, best_j] > 0

    return selected, float(demand_weights[covered].sum())


def _solve_pmedian_baseline(
    demand_coords_rad: np.ndarray,
    demand_weights: np.ndarray,
    cand_coords_rad: np.ndarray,
    cov_matrix: np.ndarray,
    budget: int,
) -> float:
    """Fast k-medoids / greedy p-median distance-minimizing baseline, evaluated on coverage."""
    # Pick top-demand nearest candidates as p-median proxy
    dist_mat = np.arccos(
        np.clip(
            np.sin(demand_coords_rad[:, 0:1]) * np.sin(cand_coords_rad[:, 0:1].T)
            + np.cos(demand_coords_rad[:, 0:1]) * np.cos(cand_coords_rad[:, 0:1].T)
            * np.cos(demand_coords_rad[:, 1:2] - cand_coords_rad[:, 1:2].T),
            -1.0,
            1.0,
        )
    ) * EARTH_RADIUS_KM

    selected: list[int] = []
    curr_min = np.full(len(demand_weights), 1e9)
    for _ in range(min(budget, len(cand_coords_rad))):
        best_j = -1
        best_obj = float("inf")
        for j in range(len(cand_coords_rad)):
            if j in selected:
                continue
            cand_min = np.minimum(curr_min, dist_mat[:, j])
            obj = float((demand_weights * cand_min).sum())
            if obj < best_obj:
                best_obj = obj
                best_j = j
        if best_j < 0:
            break
        selected.append(best_j)
        curr_min = np.minimum(curr_min, dist_mat[:, best_j])

    cov_any = (cov_matrix[:, selected].sum(axis=1) > 0) if selected else np.zeros(len(demand_weights), dtype=bool)
    return float(demand_weights[cov_any].sum())


@functools.lru_cache(maxsize=4)
def _load_optimiser_inputs(state_key: str) -> tuple[Path, Path, Path, Path, gpd.GeoDataFrame, gpd.GeoDataFrame, gpd.GeoDataFrame, BallTree | None]:
    """Load and cache optimiser GeoDataFrames and charger BallTree in memory."""
    if state_key == "maharashtra":
        out_dir = PROCESSED_DIR
        scored_path = PROCESSED_DIR / "mh_district_scored.parquet"
        h3_path = PROCESSED_DIR / "h3_urban_cells_maharashtra.parquet"
        cand_path = PROCESSED_DIR / "candidate_sites_maharashtra.parquet"
        chg_path = PROCESSED_DIR / "chargers_enriched_maharashtra.parquet"
    else:
        out_dir = PROCESSED_DIR / state_key
        scored_path = out_dir / "ka_district_scored.parquet"
        h3_path = out_dir / f"h3_urban_cells_{state_key}.parquet"
        cand_path = out_dir / f"candidate_sites_{state_key}.parquet"
        chg_path = out_dir / f"chargers_enriched_{state_key}.parquet"

    dist_gdf = gpd.read_parquet(scored_path)
    h3_gdf = gpd.read_parquet(h3_path)
    cand_gdf = gpd.read_parquet(cand_path)
    chg_gdf = gpd.read_parquet(chg_path)
    chg_rad = np.radians(chg_gdf[["latitude", "longitude"]].to_numpy())
    chg_tree = BallTree(chg_rad, metric="haversine") if len(chg_rad) > 0 else None
    return out_dir, scored_path, h3_path, cand_path, dist_gdf, h3_gdf, cand_gdf, chg_tree


def optimise_sites(
    state_key: str = "maharashtra",
    level: str = "state",
    area_id: str | None = None,
    budget: int | None = None,
    radius_km: float | None = None,
    include_baselines: bool = True,
    save_outputs: bool = True,
) -> tuple[gpd.GeoDataFrame, dict[str, Any]]:
    logger = setup_logger("09_site_optimiser")
    params = load_parameters()
    opt_cfg = params["optimiser"]
    budget = budget or int(opt_cfg["default_budget_sites"])
    radius_km = radius_km or float(opt_cfg["urban_service_radius_km"])
    max_per_dist = int(opt_cfg["max_sites_per_district"]) if level == "state" else budget
    max_sub_km = float(opt_cfg["grid_readiness_max_substation_km"])

    out_dir, scored_path, h3_path, cand_path, dist_raw, h3_raw, cand_raw, chg_tree = _load_optimiser_inputs(state_key)
    dist_gdf = dist_raw.copy()
    h3_gdf = h3_raw.copy()
    cand_gdf = cand_raw.copy()

    if level == "district" and area_id:
        h3_gdf = h3_gdf[h3_gdf["district"].str.lower() == area_id.lower()].copy()
        cand_gdf = cand_gdf[cand_gdf["district"].str.lower() == area_id.lower()].copy()
        dist_gdf = dist_gdf[dist_gdf["district"].str.lower() == area_id.lower()].copy()
    elif level == "city" and area_id:
        h3_gdf = h3_gdf[h3_gdf["district"].str.contains(area_id, case=False, na=False)].copy()
        cand_gdf = cand_gdf[cand_gdf["district"].str.contains(area_id, case=False, na=False)].copy()
    elif level == "corridor":
        cand_gdf = cand_gdf[cand_gdf["site_category"].isin(["highway_wayside_amenity", "toll_plaza", "public_fuel_outlet"])].copy()
        radius_km = float(opt_cfg["corridor_service_radius_km"])

    # Assign uncovered PCDE demand to H3 cells proportional to district gap score & PCDE total
    dist_demand_map = dist_gdf.set_index("district").apply(
        lambda r: float(r["pcde_total"]) * (0.5 + float(r["gap_score_2024"]) / 100.0), axis=1
    ).to_dict()
    cell_counts = h3_gdf.groupby("district")["h3_res8"].transform("count").clip(lower=1)
    h3_gdf = h3_gdf.copy()
    h3_gdf["cell_demand_pcde"] = np.where(
        h3_gdf["covered_2024_1km"],
        0.15 * h3_gdf["district"].map(dist_demand_map).fillna(100.0) / cell_counts,
        h3_gdf["district"].map(dist_demand_map).fillna(100.0) / cell_counts,
    )

    # Filter candidate sites by grid-readiness constraint
    eligible = cand_gdf[cand_gdf["nearest_substation_km"] <= max_sub_km].copy().reset_index(drop=True)
    if eligible.empty:
        eligible = cand_gdf.copy().reset_index(drop=True)

    # Limit candidate pool cleanly if very large while keeping top grid-ready sites per district
    if len(eligible) > 450:
        eligible = (
            eligible.sort_values(["grid_readiness_score", "data_origin"], ascending=[False, True])
            .groupby("district", group_keys=False)
            .head(14)
            .reset_index(drop=True)
        )

    demand_df = h3_gdf.reset_index(drop=True)
    d_rad = np.radians(demand_df[["latitude", "longitude"]].to_numpy())
    c_rad = np.radians(eligible[["latitude", "longitude"]].to_numpy())
    tree = BallTree(c_rad, metric="haversine")
    nbr_lists = tree.query_radius(d_rad, r=radius_km / EARTH_RADIUS_KM)

    cov_mat = np.zeros((len(demand_df), len(eligible)), dtype=float)
    for i, nbrs in enumerate(nbr_lists):
        for j in nbrs:
            cov_mat[i, int(j)] = 1.0

    demand_weights = demand_df["cell_demand_pcde"].to_numpy(dtype=float)
    cand_districts = eligible["district"].astype(str).tolist()
    dist_idx_map: dict[str, list[int]] = {}
    for j, d in enumerate(cand_districts):
        dist_idx_map.setdefault(d, []).append(j)

    t0 = time.perf_counter()
    sel_ilp, cov_ilp, solver_name = _solve_mclp_ilp(demand_weights, cov_mat, budget, dist_idx_map, max_per_dist)
    t_ilp = round(time.perf_counter() - t0, 3)
    ilp_cov_demand = float(demand_weights[cov_ilp].sum())

    if include_baselines:
        t1 = time.perf_counter()
        _, greedy_cov_demand = _solve_greedy(demand_weights, cov_mat, budget, cand_districts, max_per_dist)
        t_greedy = round(time.perf_counter() - t1, 3)
        pmed_cov_demand = _solve_pmedian_baseline(d_rad, demand_weights, c_rad, cov_mat, budget)
    else:
        greedy_cov_demand = ilp_cov_demand
        t_greedy = 0.0
        pmed_cov_demand = 0.0

    # Compute marginal covered demand & distance to nearest existing charger per selected site
    total_demand = max(float(demand_weights.sum()), 1e-6)
    selected_rows: list[dict[str, Any]] = []
    remaining = list(sel_ilp)
    already_cov = np.zeros(len(demand_df), dtype=bool)
    rank = 1
    now = datetime.now(timezone.utc).isoformat()

    # Batch nearest-charger query once for all selected sites
    if chg_tree is not None and sel_ilp:
        sel_rad = np.radians(eligible.iloc[sel_ilp][["latitude", "longitude"]].to_numpy())
        d_chg_all, _ = chg_tree.query(sel_rad, k=1)
        chg_dist_map = {int(j): round(float(d_chg_all[idx, 0] * EARTH_RADIUS_KM), 2) for idx, j in enumerate(sel_ilp)}
    else:
        chg_dist_map = {}

    # Order selected ILP sites greedily by marginal contribution using vectorized matmul
    while remaining:
        uncov_w = np.where(~already_cov, demand_weights, 0.0)
        rem_arr = np.array(remaining, dtype=int)
        gains = cov_mat[:, rem_arr].T @ uncov_w
        best_j = int(rem_arr[int(np.argmax(gains))])
        marginal_dem = float(gains[int(np.argmax(gains))])
        already_cov |= cov_mat[:, best_j] > 0
        remaining.remove(best_j)

        row = eligible.loc[best_j]
        dist_chg_km = chg_dist_map.get(best_j, 99.9)

        selected_rows.append({
            "rank": rank,
            "candidate_id": row["candidate_id"],
            "site_name": row["site_name"],
            "site_category": row["site_category"],
            "district": row["district"],
            "latitude": round(float(row["latitude"]), 5),
            "longitude": round(float(row["longitude"]), 5),
            "h3_res8": row["h3_res8"] or h3.latlng_to_cell(float(row["latitude"]), float(row["longitude"]), 8),
            "covered_pcde_demand": round(marginal_dem, 1),
            "covered_demand_share_pct": round(marginal_dem / total_demand * 100.0, 2),
            "nearest_substation_km": float(row["nearest_substation_km"]),
            "grid_readiness_score": float(row["grid_readiness_score"]),
            "dist_to_existing_charger_km": dist_chg_km,
            "recommended_fast_chargers": 4 if row["site_category"] in ("highway_wayside_amenity", "toll_plaza", "bus_depot") else 2,
            "data_origin": row["data_origin"],
            "grid_origin": row["grid_origin"],
            "solver": solver_name,
            "optimised_at": now,
            "geometry": row["geometry"],
        })
        rank += 1

    sites_gdf = gpd.GeoDataFrame(selected_rows, crs="EPSG:4326")
    gain_vs_greedy = round((ilp_cov_demand - greedy_cov_demand) / max(greedy_cov_demand, 1e-6) * 100.0, 2)
    stats = {
        "state": state_key,
        "level": level,
        "budget": budget,
        "selected_sites": int(len(sites_gdf)),
        "solver": solver_name,
        "service_radius_km": radius_km,
        "ilp_covered_pct": round(ilp_cov_demand / total_demand * 100.0, 2),
        "greedy_covered_pct": round(greedy_cov_demand / total_demand * 100.0, 2),
        "pmedian_covered_pct": round(pmed_cov_demand / total_demand * 100.0, 2),
        "ilp_gain_over_greedy_pct": gain_vs_greedy,
        "ilp_runtime_s": t_ilp,
        "greedy_runtime_s": t_greedy,
    }

    if save_outputs:
        prefix = "mh" if state_key == "maharashtra" else state_key[:2].lower()
        out_pq = out_dir / f"{prefix}_mclp_sites.parquet"
        out_gj = out_dir / f"{prefix}_mclp_sites.geojson"
        sites_gdf.to_parquet(out_pq, index=False)
        sites_gdf.to_file(out_gj, driver="GeoJSON")

        OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
        slug = f"{state_key}_{level}" + (f"_{area_id.lower().replace(' ', '_')}" if area_id else "")
        out_csv = OUTPUTS_DIR / f"sites_{slug}.csv"
        out_xlsx = OUTPUTS_DIR / f"sites_{slug}.xlsx"
        sites_gdf.drop(columns=["geometry"]).to_csv(out_csv, index=False)
        sites_gdf.drop(columns=["geometry"]).to_excel(out_xlsx, index=False)
        update_manifest(f"09_site_optimiser_{slug}", [scored_path, h3_path, cand_path], [out_pq, out_gj, out_csv, out_xlsx], stats)

    logger.info(
        "[%s] Optimised %d sites (%s, %.3fs) | ILP cov=%.1f%% vs Greedy=%.1f%% vs p-Median=%.1f%%",
        state_key, len(sites_gdf), solver_name, t_ilp,
        stats["ilp_covered_pct"], stats["greedy_covered_pct"], stats["pmedian_covered_pct"]
    )
    return sites_gdf, stats


def main() -> None:
    parser = argparse.ArgumentParser(description="Run MCLP site optimiser and baseline comparisons.")
    parser.add_argument("--state", default="maharashtra", choices=["maharashtra", "karnataka"])
    parser.add_argument("--level", default="state", choices=["state", "district", "city", "corridor"])
    parser.add_argument("--id", dest="area_id", default=None)
    parser.add_argument("--budget", type=int, default=None)
    parser.add_argument("--radius", type=float, default=None)
    args = parser.parse_args()
    optimise_sites(args.state, args.level, args.area_id, args.budget, args.radius)


if __name__ == "__main__":
    main()
