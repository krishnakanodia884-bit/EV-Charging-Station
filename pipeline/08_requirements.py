"""
Step 08: Energy-Based & Norm-Based Charger Requirement Estimator + Monte Carlo Uncertainty.

Computes per district and per vehicle class:
1. Energy-based requirement: sum_c (EV_stock_c * daily_kWh_c * public_share_c / (kW_c * hrs_c * util_c))
2. Norm-based requirement: max(MoP 2022/2024 urban grid cells, corridor 20/25 km gap closures)
3. Recommendation = max(energy_based, norm_based) - effective_functional_supply, floored at 0
4. Monte Carlo uncertainty bands (p10, p50, p90) + Tornado sensitivity chart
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

from pipeline.config import OUTPUTS_DIR, PROCESSED_DIR, load_parameters, setup_logger, update_manifest


def _energy_chargers_for_row(row: pd.Series, classes_cfg: dict[str, Any], util_mult: float = 1.0, pub_mult: float = 1.0) -> float:
    total = 0.0
    for cls_key, spec in classes_cfg.items():
        ev = float(row.get(f"fy30_{cls_key}", 0.0))
        daily_kwh = float(spec["daily_energy_kwh"])
        pub_share = min(float(spec["public_charging_share"]) * pub_mult, 0.95)
        cap_day = float(spec["charger_power_kw"]) * float(spec["usable_hours"]) * min(float(spec["target_utilisation"]) * util_mult, 0.85)
        total += (ev * daily_kwh * pub_share) / max(cap_day, 1e-6)
    return total


def run(state_key: str = "maharashtra") -> pd.DataFrame:
    logger = setup_logger("08_requirements")
    params = load_parameters()
    seed = int(params["meta"]["random_seed"])
    classes_cfg = params["vehicle_classes"]["classes"]
    mc_draws = int(params["sensitivity"]["requirement_mc_draws"])

    if state_key == "maharashtra":
        out_dir = PROCESSED_DIR
        scored_path = PROCESSED_DIR / "mh_district_scored.parquet"
        scored_gj = PROCESSED_DIR / "mh_district_scored.geojson"
        fc_path = PROCESSED_DIR / "mh_forecast_fy30.parquet"
        out_req = PROCESSED_DIR / "mh_requirements_fy30.parquet"
        out_tornado = OUTPUTS_DIR / "tornado_sensitivity_maharashtra.png"
    else:
        out_dir = PROCESSED_DIR / state_key
        scored_path = out_dir / "ka_district_scored.parquet"
        scored_gj = out_dir / "ka_district_scored.geojson"
        fc_path = out_dir / "ka_forecast_fy30.parquet"
        out_req = out_dir / "ka_requirements_fy30.parquet"
        out_tornado = OUTPUTS_DIR / f"tornado_sensitivity_{state_key}.png"

    gdf = gpd.read_parquet(scored_path).copy()
    fc_df = pd.read_parquet(fc_path)

    supply_map = gdf.set_index("district")["effective_chargers"].to_dict()
    urban_area_map = gdf.set_index("district")["urban_area_proxy_km2"].to_dict()
    corr_km_map = gdf.set_index("district")["corridor_total_km"].to_dict()

    rng = np.random.default_rng(seed)
    req_rows: list[dict[str, Any]] = []
    now = datetime.now(timezone.utc).isoformat()

    for _, frow in fc_df.iterrows():
        dist = frow["district"]
        scen = frow["scenario"]
        eff_supply = float(supply_map.get(dist, 0.0))
        urban_km2 = float(urban_area_map.get(dist, 100.0))
        corr_km = float(corr_km_map.get(dist, 0.0))

        energy_req = float(np.ceil(_energy_chargers_for_row(frow, classes_cfg)))
        norm_2022 = float(np.ceil(urban_km2 / 9.0 + corr_km / 25.0))
        norm_2024 = float(np.ceil(urban_km2 / 1.0 + corr_km / 20.0))

        total_req_2022 = max(energy_req, norm_2022)
        total_req_2024 = max(energy_req, norm_2024)
        add_2022 = max(0, int(round(total_req_2022 - eff_supply)))
        add_2024 = max(0, int(round(total_req_2024 - eff_supply)))

        # Monte Carlo uncertainty over public share (+-20%) & utilisation (+-18%)
        pub_samples = rng.normal(1.0, 0.12, size=mc_draws).clip(0.65, 1.35)
        util_samples = rng.normal(1.0, 0.10, size=mc_draws).clip(0.70, 1.30)
        mc_vals = np.array([
            max(0.0, max(_energy_chargers_for_row(frow, classes_cfg, util_mult=u, pub_mult=p), norm_2022) - eff_supply)
            for p, u in zip(pub_samples, util_samples)
        ])

        req_rows.append({
            "district": dist,
            "state": frow["state"],
            "scenario": scen,
            "fy30_total_ev": int(frow["fy30_total_ev"]),
            "effective_functional_chargers": round(eff_supply, 2),
            "energy_based_total_req": int(energy_req),
            "norm_2022_total_req": int(norm_2022),
            "norm_2024_total_req": int(norm_2024),
            "additional_chargers_norm2022": add_2022,
            "additional_chargers_norm2024": add_2024,
            "mc_p10_norm2022": int(round(np.percentile(mc_vals, 10))),
            "mc_p50_norm2022": int(round(np.percentile(mc_vals, 50))),
            "mc_p90_norm2022": int(round(np.percentile(mc_vals, 90))),
            "data_origin": "modelled",
            "computed_at": now,
        })

    req_df = pd.DataFrame(req_rows)
    req_df.to_parquet(out_req, index=False)

    # Sync scenario columns back to scored GeoParquet + GeoJSON so API reads precomputed requirements
    for scen in ("conservative", "baseline", "accelerated"):
        sub = req_df[req_df["scenario"] == scen].set_index("district")
        gdf[f"chargers_needed_fy30_{scen}"] = gdf["district"].map(sub["additional_chargers_norm2022"]).astype(int)
        gdf[f"chargers_needed_fy30_2024_{scen}"] = gdf["district"].map(sub["additional_chargers_norm2024"]).astype(int)
        gdf[f"chargers_needed_fy30_p10_{scen}"] = gdf["district"].map(sub["mc_p10_norm2022"]).astype(int)
        gdf[f"chargers_needed_fy30_p90_{scen}"] = gdf["district"].map(sub["mc_p90_norm2022"]).astype(int)

    gdf.to_parquet(scored_path, index=False)
    web_gdf = gdf.copy()
    web_gdf["geometry"] = web_gdf.geometry.simplify(0.002, preserve_topology=True)
    web_gdf.to_file(scored_gj, driver="GeoJSON")

    # Build Tornado Sensitivity Chart for Baseline state total
    base_fc = fc_df[fc_df["scenario"] == "baseline"]
    base_state_energy = sum(_energy_chargers_for_row(r, classes_cfg) for _, r in base_fc.iterrows())
    tornado_items = []
    for label, p_lo, p_hi, u_lo, u_hi, k_lo, k_hi in [
        ("Public Charging Share (+/-20%)", 0.80, 1.20, 1.0, 1.0, 1.0, 1.0),
        ("Target Utilisation (+/-20%)", 1.0, 1.0, 1.20, 0.80, 1.0, 1.0),
        ("FY2030 EV Adoption Band (Cons vs Acc)", 1.0, 1.0, 1.0, 1.0, 0.72, 1.32),
    ]:
        low_v = sum(_energy_chargers_for_row(r, classes_cfg, util_mult=u_lo, pub_mult=p_lo) * k_lo for _, r in base_fc.iterrows())
        high_v = sum(_energy_chargers_for_row(r, classes_cfg, util_mult=u_hi, pub_mult=p_hi) * k_hi for _, r in base_fc.iterrows())
        tornado_items.append((label, low_v - base_state_energy, high_v - base_state_energy))

    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    fig, ax = plt.subplots(figsize=(8.0, 3.8))
    y_pos = np.arange(len(tornado_items))
    for i, (lbl, d_lo, d_hi) in enumerate(tornado_items):
        ax.barh(i, d_lo, color="#38bdf8", height=0.5, label="Downside" if i == 0 else "")
        ax.barh(i, d_hi, color="#f97316", height=0.5, label="Upside" if i == 0 else "")
    ax.axvline(0, color="#334155", linewidth=1)
    ax.set_yticks(y_pos)
    ax.set_yticklabels([x[0] for x in tornado_items])
    ax.set_xlabel(f"Delta Chargers vs Baseline ({int(round(base_state_energy)):,} chargers)")
    ax.set_title(f"{state_key.title()} FY2030 Requirement Sensitivity (Tornado)")
    ax.legend()
    plt.tight_layout()
    fig.savefig(out_tornado, dpi=150)
    plt.close(fig)

    base_sum = req_df[req_df["scenario"] == "baseline"]["additional_chargers_norm2022"].sum()
    update_manifest(
        f"08_requirements_{state_key}",
        [scored_path, fc_path],
        [out_req, scored_path, scored_gj, out_tornado],
        {"baseline_additional_chargers_norm2022": int(base_sum)},
    )
    logger.info("[%s] Requirements complete: Baseline FY30 additional chargers (MoP 2022)=%d", state_key, int(base_sum))
    return req_df


def main() -> None:
    parser = argparse.ArgumentParser(description="Compute energy-based & norm-based FY2030 charger requirements.")
    parser.add_argument("--state", default="maharashtra", choices=["maharashtra", "karnataka"])
    args = parser.parse_args()
    run(args.state)


if __name__ == "__main__":
    main()
