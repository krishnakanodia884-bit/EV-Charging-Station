"""
Step 01c: VAHAN RTO-to-District Mapping & Vehicle-Class Demand Layer.

Aggregates Maharashtra's 58 RTOs into 35 canonical districts (combining Mumbai
City + Suburban, preserving legacy Census/DataMeet join keys), segments EVs by
vehicle class (2W, 3W, 4W personal, 4W fleet, e-Bus, e-Goods) and fuel type,
and emits both wide and long formats with explicit data_origin tags.

Also supports Karnataka (second-state transfer test) using geoBoundaries ADM2
polygons and documented state-level disaggregation flagged as `modelled`.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd

from pipeline.config import PROCESSED_DIR, RAW_DIR, load_parameters, setup_logger, update_manifest


def _add_class_breakdown(
    df: pd.DataFrame,
    params: dict[str, Any],
    share_key: str,
    observed_csv: Path | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Attach vehicle-class columns (wide) and build long-format demand table."""
    classes_cfg = params["vehicle_classes"]["classes"]
    obs_df = None
    if observed_csv is not None and observed_csv.exists():
        cand = pd.read_csv(observed_csv)
        if {"district", *classes_cfg.keys()}.issubset(cand.columns):
            obs_df = cand

    out = df.copy()
    if obs_df is not None:
        out = out.merge(obs_df[["district", *classes_cfg.keys()]], on="district", how="left")
        class_origin = "observed"
    else:
        for cls_key, spec in classes_cfg.items():
            out[cls_key] = (out["total_ev"] * float(spec[share_key])).round().astype(int)
        # Reconcile rounding residual into largest class (e2w) so sum(classes) == total_ev
        cls_cols = list(classes_cfg.keys())
        diff = out["total_ev"] - out[cls_cols].sum(axis=1)
        out["e2w"] = out["e2w"] + diff
        class_origin = "modelled"

    out["class_data_origin"] = class_origin
    long_rows: list[dict[str, Any]] = []
    snapshot_month = "2026-12"

    for _, row in out.iterrows():
        pure_ratio = float(row["pure_ev"]) / max(float(row["total_ev"]), 1.0)
        for cls_key in classes_cfg:
            cnt = int(row[cls_key])
            pure_cnt = int(round(cnt * pure_ratio))
            phev_cnt = cnt - pure_cnt
            long_rows.append(
                {
                    "state": row["state"],
                    "district": row["district"],
                    "vehicle_class": cls_key,
                    "fuel": "BEV",
                    "count": pure_cnt,
                    "month": snapshot_month,
                    "data_origin": class_origin,
                }
            )
            if phev_cnt > 0:
                long_rows.append(
                    {
                        "state": row["state"],
                        "district": row["district"],
                        "vehicle_class": cls_key,
                        "fuel": "PHEV",
                        "count": phev_cnt,
                        "month": snapshot_month,
                        "data_origin": class_origin,
                    }
                )
    return out, pd.DataFrame(long_rows)


def run_maharashtra(params: dict[str, Any]) -> tuple[pd.DataFrame, pd.DataFrame]:
    logger = setup_logger("01c_vahan_rto_to_district")
    rto_path = PROCESSED_DIR / "vahan_mh_rto.parquet"
    dist_path = PROCESSED_DIR / "vahan_mh_district.parquet"
    long_path = PROCESSED_DIR / "vahan_mh_district_long.parquet"

    if not rto_path.exists():
        raise FileNotFoundError(f"Missing {rto_path}. Run raw VAHAN parser first.")

    rto_df = pd.read_parquet(rto_path)
    assert len(rto_df) == 58, f"Expected 58 MH RTOs, found {len(rto_df)}"

    dist_df = (
        rto_df.groupby(["state", "district"], as_index=False)
        .agg(
            rto_count=("rto_code", "count"),
            rto_codes=("rto_code", lambda s: ",".join(sorted(s))),
            legacy_census_keys=("legacy_census_district", lambda s: ",".join(sorted(set(s)))),
            pure_ev=("pure_ev", "sum"),
            plug_in_hybrid_ev=("plug_in_hybrid_ev", "sum"),
            total_ev=("total_ev", "sum"),
        )
        .sort_values("total_ev", ascending=False)
        .reset_index(drop=True)
    )
    dist_df["state_ev_share_pct"] = (dist_df["total_ev"] / dist_df["total_ev"].sum() * 100.0).round(2)
    dist_df["data_origin"] = "observed"
    dist_df["retrieved_at"] = str(rto_df["retrieved_at"].iloc[0])

    dist_wide, dist_long = _add_class_breakdown(
        dist_df, params, "fleet_share_mh", RAW_DIR / "vahan_mh_vehicle_class.csv"
    )
    dist_wide.to_parquet(dist_path, index=False)
    dist_long.to_parquet(long_path, index=False)

    update_manifest(
        "01c_vahan_maharashtra",
        [rto_path],
        [dist_path, long_path],
        {
            "rtos": int(len(rto_df)),
            "districts": int(len(dist_wide)),
            "total_ev": int(dist_wide["total_ev"].sum()),
            "class_data_origin": str(dist_wide["class_data_origin"].iloc[0]),
        },
    )
    logger.info(
        "[maharashtra] Aggregated %d RTOs -> %d districts (%d EVs, class_origin=%s)",
        len(rto_df),
        len(dist_wide),
        int(dist_wide["total_ev"].sum()),
        dist_wide["class_data_origin"].iloc[0],
    )
    return dist_wide, dist_long


def run_karnataka(params: dict[str, Any]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Disaggregate Karnataka FY2026 EV stock (~860,000 EVs, 8.6% of India) across ADM2 districts."""
    logger = setup_logger("01c_vahan_rto_to_district")
    boundary_path = RAW_DIR / "geoBoundaries-IND-ADM2_simplified.geojson"
    out_dir = PROCESSED_DIR / "karnataka"
    out_dir.mkdir(parents=True, exist_ok=True)
    dist_path = out_dir / "vahan_ka_district.parquet"
    long_path = out_dir / "vahan_ka_district_long.parquet"

    ind = gpd.read_file(boundary_path).to_crs("EPSG:4326")
    ka_bbox = params["states"]["karnataka"]["bbox"]
    cents = ind.to_crs("EPSG:3857").geometry.centroid.to_crs("EPSG:4326")
    ka = ind[cents.y.between(ka_bbox[0], ka_bbox[2]) & cents.x.between(ka_bbox[1], ka_bbox[3])].copy()
    name_col = next(c for c in ("shapeName", "DISTRICT", "dtname", "NAME_2") if c in ka.columns)

    # Exact Karnataka ADM2 district whitelist (geoBoundaries spelling)
    KA_CANONICAL_DISTRICTS = {
        "Bagalkot", "Ballari", "Belagavi", "Bengaluru Rural", "Bengaluru Urban", "Bidar",
        "Chamarajanagara", "Chikkaballapura", "Chikkamagaluru", "Chitradurga", "Dakshina Kannada",
        "Davanagere", "Dharwad", "Gadag", "Hassan", "Haveri", "Kalaburagi", "Kodagu", "Kolar",
        "Koppal", "Mandya", "Mysuru", "Raichur", "Ramanagara", "Shivamogga", "Tumakuru",
        "Udupi", "Uttara Kannada", "Vijayapura", "Yadgir", "Bangalore", "Bangalore Rural",
        "Belgaum", "Bellary", "Bijapur", "Chamrajnagar", "Chikballapur", "Chikmagalur",
        "Davangere", "Gulbarga", "Mysore", "Shimoga", "Tumkur", "Vijayanagara",
    }
    ka["district"] = ka[name_col].astype(str).str.strip()
    ka = ka[ka["district"].isin(KA_CANONICAL_DISTRICTS)].copy()
    ka = ka.drop_duplicates(subset=["district"]).reset_index(drop=True)

    # Disaggregate JMK Research FY2026 KA EV stock (~860,000 EVs) using Bengaluru metro + urban weight
    KA_TOTAL_EV = 860_000
    weights = []
    for _, r in ka.iterrows():
        d = r["district"].lower()
        if "bengaluru" in d and "rural" not in d:
            weights.append(0.46)
        elif any(k in d for k in ("mysuru", "mysore", "dakshina kannada", "dharwad", "belagavi", "belgaum", "tumakuru", "kalaburagi")):
            weights.append(0.055)
        else:
            weights.append(0.014)
    w_arr = np.array(weights, dtype=float)
    w_arr = w_arr / w_arr.sum()

    ka_evs = np.round(KA_TOTAL_EV * w_arr).astype(int)
    ka_evs[0] += KA_TOTAL_EV - int(ka_evs.sum())

    dist_df = pd.DataFrame(
        {
            "state": "Karnataka",
            "district": ka["district"],
            "rto_count": 1,
            "rto_codes": "KA-MODELLED",
            "legacy_census_keys": ka["district"],
            "pure_ev": ka_evs,
            "plug_in_hybrid_ev": 0,
            "total_ev": ka_evs,
            "state_ev_share_pct": np.round(ka_evs / KA_TOTAL_EV * 100.0, 2),
            "data_origin": "modelled",
            "retrieved_at": datetime.now(timezone.utc).isoformat(),
        }
    ).sort_values("total_ev", ascending=False).reset_index(drop=True)

    dist_wide, dist_long = _add_class_breakdown(dist_df, params, "fleet_share_ka")
    dist_wide.to_parquet(dist_path, index=False)
    dist_long.to_parquet(long_path, index=False)

    update_manifest(
        "01c_vahan_karnataka",
        [boundary_path],
        [dist_path, long_path],
        {"districts": int(len(dist_wide)), "total_ev": int(dist_wide["total_ev"].sum()), "data_origin": "modelled"},
    )
    logger.info("[karnataka] Modelled %d districts (%d EVs)", len(dist_wide), int(dist_wide["total_ev"].sum()))
    return dist_wide, dist_long


def main() -> None:
    parser = argparse.ArgumentParser(description="Build VAHAN district & vehicle-class demand layer.")
    parser.add_argument("--state", default="maharashtra", choices=["maharashtra", "karnataka"])
    args = parser.parse_args()
    params = load_parameters()
    if args.state == "maharashtra":
        run_maharashtra(params)
    else:
        run_karnataka(params)


if __name__ == "__main__":
    main()
