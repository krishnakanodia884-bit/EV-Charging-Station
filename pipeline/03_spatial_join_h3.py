"""
Step 03: Spatial Join to District Boundaries & H3 Hexagonal Grid (Res 8 & Res 7).

Assigns public stations to canonical ADM2 districts and H3 hexagons (res 8 for
MoP 2024 1x1 km norm, res 7 for MoP 2022 3x3 km norm), generates urban H3 grid
footprints per district (using built-up urban proxies until GHSL/WorldCover
rasters are mounted), and writes the enriched charger & district baseline layers.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

import geopandas as gpd
import h3
import numpy as np
import pandas as pd
from shapely.geometry import Point, Polygon

from pipeline.config import PROCESSED_DIR, RAW_DIR, load_parameters, setup_logger, update_manifest

MH_NAME_TO_CANONICAL: dict[str, str] = {
    "ahmadnagar": "Ahilyanagar",
    "ahmednagar": "Ahilyanagar",
    "ahilyanagar": "Ahilyanagar",
    "akola": "Akola",
    "amravati": "Amravati",
    "aurangabad": "Chhatrapati Sambhajinagar",
    "chhatrapati sambhajinagar": "Chhatrapati Sambhajinagar",
    "bid": "Beed",
    "beed": "Beed",
    "bhandara": "Bhandara",
    "buldana": "Buldhana",
    "buldhana": "Buldhana",
    "chandrapur": "Chandrapur",
    "dhule": "Dhule",
    "gadchiroli": "Gadchiroli",
    "gondiya": "Gondia",
    "gondia": "Gondia",
    "hingoli": "Hingoli",
    "jalgaon": "Jalgaon",
    "jalna": "Jalna",
    "kolhapur": "Kolhapur",
    "latur": "Latur",
    "mumbai": "Mumbai (City & Suburban)",
    "mumbai city": "Mumbai (City & Suburban)",
    "mumbai suburban": "Mumbai (City & Suburban)",
    "greater mumbai": "Mumbai (City & Suburban)",
    "nagpur": "Nagpur",
    "nanded": "Nanded",
    "nandurbar": "Nandurbar",
    "nashik": "Nashik",
    "nasik": "Nashik",
    "osmanabad": "Dharashiv",
    "dharashiv": "Dharashiv",
    "palghar": "Palghar",
    "parbhani": "Parbhani",
    "pune": "Pune",
    "raigarh": "Raigad",
    "raigad": "Raigad",
    "ratnagiri": "Ratnagiri",
    "sangli": "Sangli",
    "satara": "Satara",
    "sindhudurg": "Sindhudurg",
    "solapur": "Solapur",
    "sholapur": "Solapur",
    "thane": "Thane",
    "wardha": "Wardha",
    "washim": "Washim",
    "yavatmal": "Yavatmal",
}


def to_h3(lat: float, lon: float, res: int) -> str:
    return h3.latlng_to_cell(lat, lon, res) if hasattr(h3, "latlng_to_cell") else h3.geo_to_h3(lat, lon, res)


def cell_to_polygon(cell_id: str) -> Polygon:
    boundary = h3.cell_to_boundary(cell_id) if hasattr(h3, "cell_to_boundary") else h3.h3_to_geo_boundary(cell_id)
    # h3 returns (lat, lon) pairs; shapely expects (lon, lat)
    return Polygon([(lon, lat) for lat, lon in boundary])


def _load_state_polygons(
    boundary_path: Path,
    state_key: str,
    target_districts: set[str],
    params: dict[str, Any],
) -> gpd.GeoDataFrame:
    ind_adm2 = gpd.read_file(boundary_path).to_crs("EPSG:4326")
    name_col = next(c for c in ("shapeName", "DISTRICT", "dtname", "NAME_2") if c in ind_adm2.columns)
    bbox = params["states"][state_key]["bbox"]
    centroids = ind_adm2.to_crs("EPSG:3857").geometry.centroid.to_crs("EPSG:4326")
    in_bbox = centroids.y.between(bbox[0] - 0.05, bbox[2] + 0.1) & centroids.x.between(bbox[1] - 0.05, bbox[3] + 0.1)
    sub = ind_adm2[in_bbox].copy()

    if state_key == "maharashtra":
        sub["district"] = sub[name_col].astype(str).str.strip().str.lower().map(MH_NAME_TO_CANONICAL)
        polys = sub.dropna(subset=["district"]).dissolve(by="district", as_index=False)[["district", "geometry"]]
    else:
        sub["district"] = sub[name_col].astype(str).str.strip()
        sub = sub[sub["district"].isin(target_districts)].copy()
        polys = sub.dissolve(by="district", as_index=False)[["district", "geometry"]]
    return polys


def _build_urban_h3_grid(
    polys: gpd.GeoDataFrame,
    chargers_state: gpd.GeoDataFrame,
    params: dict[str, Any],
) -> gpd.GeoDataFrame:
    """Create H3 res-8 urban footprint cells around district hubs & existing stations."""
    urban_cfg = params["urban_extent"]
    metro_kws = [k.lower() for k in urban_cfg["metro_keywords"]]
    covered_res8 = set(chargers_state["h3_res8"].astype(str))
    covered_res7 = set(chargers_state["h3_res7"].astype(str))

    rows: list[dict[str, Any]] = []
    seen_cells: set[str] = set()
    utm_crs = params["meta"]["crs_metric_west"]
    cents = polys.to_crs(utm_crs).geometry.centroid.to_crs("EPSG:4326")

    for idx, row in polys.iterrows():
        dist = row["district"]
        is_metro = any(kw in dist.lower() for kw in metro_kws)
        # Approximate urban core radius via k-ring around district centroid + station hexes
        ring_k = 4 if is_metro else 2
        c_pt = cents.iloc[idx]
        center_cell = to_h3(float(c_pt.y), float(c_pt.x), 8)
        candidate_cells = set(h3.grid_disk(center_cell, ring_k))
        # Also include local neighborhood of observed stations in this district
        dist_stns = chargers_state[chargers_state["district"] == dist]
        for cell in dist_stns["h3_res8"]:
            candidate_cells.update(h3.grid_disk(str(cell), 1))

        for cell in sorted(candidate_cells):
            if cell in seen_cells:
                continue
            seen_cells.add(cell)
            lat, lon = h3.cell_to_latlng(cell)
            res7 = to_h3(lat, lon, 7)
            rows.append(
                {
                    "h3_res8": cell,
                    "h3_res7": res7,
                    "district": dist,
                    "latitude": float(lat),
                    "longitude": float(lon),
                    "covered_2024_1km": cell in covered_res8,
                    "covered_2022_3km": res7 in covered_res7,
                    "data_origin": "modelled",
                    "geometry": cell_to_polygon(cell),
                }
            )
    return gpd.GeoDataFrame(rows, crs="EPSG:4326")


def run(state_key: str = "maharashtra") -> tuple[gpd.GeoDataFrame, gpd.GeoDataFrame]:
    logger = setup_logger("03_spatial_join_h3")
    params = load_parameters()
    state_cfg = params["states"][state_key]
    boundary_path = RAW_DIR / "geoBoundaries-IND-ADM2_simplified.geojson"

    if state_key == "maharashtra":
        out_dir = PROCESSED_DIR
        master_path = PROCESSED_DIR / "chargers_master_maharashtra.parquet"
        vahan_path = PROCESSED_DIR / "vahan_mh_district.parquet"
        out_enriched = PROCESSED_DIR / "chargers_enriched_maharashtra.parquet"
        out_baseline = PROCESSED_DIR / "mh_district_baseline.parquet"
        out_h3 = PROCESSED_DIR / "h3_urban_cells_maharashtra.parquet"
    else:
        out_dir = PROCESSED_DIR / state_key
        out_dir.mkdir(parents=True, exist_ok=True)
        master_path = out_dir / f"chargers_master_{state_key}.parquet"
        vahan_path = out_dir / "vahan_ka_district.parquet"
        out_enriched = out_dir / f"chargers_enriched_{state_key}.parquet"
        out_baseline = out_dir / "ka_district_baseline.parquet"
        out_h3 = out_dir / f"h3_urban_cells_{state_key}.parquet"

    chargers = gpd.read_parquet(master_path).to_crs("EPSG:4326")
    vahan_dist = pd.read_parquet(vahan_path)
    tata_path = PROCESSED_DIR / "tata_benchmark_clean.parquet"
    tata_pub = None
    if tata_path.exists():
        tata_df = gpd.read_parquet(tata_path)
        tata_pub = tata_df[
            tata_df["state_raw"].astype(str).str.lower().eq(state_cfg["name"].lower())
            & (tata_df["access_type"] == "public")
        ].copy()

    polys = _load_state_polygons(boundary_path, state_key, set(vahan_dist["district"]), params)
    missing = sorted(set(vahan_dist["district"]) - set(polys["district"]))
    if missing:
        logger.warning("[%s] Missing district polygons: %s", state_key, missing)

    chargers["h3_res8"] = [to_h3(lat, lon, 8) for lat, lon in zip(chargers["latitude"], chargers["longitude"])]
    chargers["h3_res7"] = [to_h3(lat, lon, 7) for lat, lon in zip(chargers["latitude"], chargers["longitude"])]

    public_chargers = chargers[chargers["access_type"] == "public"].copy()
    chargers_state = gpd.sjoin(public_chargers, polys, how="inner", predicate="within").drop(columns=["index_right"])
    chargers_state.to_parquet(out_enriched, index=False)

    h3_grid = _build_urban_h3_grid(polys, chargers_state, params)
    h3_grid.to_parquet(out_h3, index=False)

    non_op_share = float(params["supply"]["non_operational_share"]["value"])
    open_agg = chargers_state.groupby("district", as_index=False).agg(
        open_stations=("station_uid", "count"),
        open_chargers=("charger_count", "sum"),
        open_fast_dc_stations=("power_class", lambda s: s.isin(["fast_dc", "ultra_fast_dc"]).sum()),
        h3_res8_cells_covered=("h3_res8", "nunique"),
        h3_res7_cells_covered=("h3_res7", "nunique"),
        mean_confidence=("confidence_score", "mean"),
    )

    district_gdf = polys.merge(vahan_dist, on="district", how="left").merge(open_agg, on="district", how="left")
    if tata_pub is not None and not tata_pub.empty:
        tata_state = gpd.sjoin(tata_pub, polys, how="inner", predicate="within").drop(columns=["index_right"])
        tata_agg = tata_state.groupby("district", as_index=False).agg(
            tata_pub_stations=("source_record_id", "count"),
            tata_pub_connectors=("charger_count", "sum"),
            tata_operational_stations=("status_norm", lambda s: (s == "operational").sum()),
        )
        district_gdf = district_gdf.merge(tata_agg, on="district", how="left")

    for col in (
        "open_stations",
        "open_chargers",
        "open_fast_dc_stations",
        "h3_res8_cells_covered",
        "h3_res7_cells_covered",
        "tata_pub_stations",
        "tata_pub_connectors",
        "tata_operational_stations",
    ):
        if col in district_gdf.columns:
            district_gdf[col] = district_gdf[col].fillna(0).astype(int)

    utm_crs = params["meta"]["crs_metric_west"]
    district_gdf["area_km2"] = (district_gdf.to_crs(utm_crs).geometry.area / 1e6).round(1)
    district_gdf["effective_open_chargers"] = (district_gdf["open_chargers"] * (1.0 - non_op_share)).round(2)
    district_gdf["evs_per_effective_charger"] = np.where(
        district_gdf["effective_open_chargers"] > 0,
        (district_gdf["total_ev"] / district_gdf["effective_open_chargers"]).round(1),
        np.nan,
    )

    district_gdf.to_parquet(out_baseline, index=False)
    update_manifest(
        f"03_spatial_join_h3_{state_key}",
        [master_path, vahan_path, boundary_path],
        [out_enriched, out_baseline, out_h3],
        {
            "districts": int(len(district_gdf)),
            "public_stations_in_state": int(len(chargers_state)),
            "urban_h3_cells": int(len(h3_grid)),
        },
    )
    logger.info(
        "[%s] Joined %d/%d public stations into %d districts (%d H3 urban cells)",
        state_key,
        len(chargers_state),
        len(public_chargers),
        len(district_gdf),
        len(h3_grid),
    )
    return chargers_state, district_gdf


def main() -> None:
    parser = argparse.ArgumentParser(description="Spatial join chargers & VAHAN districts with H3 grid.")
    parser.add_argument("--state", default="maharashtra", choices=["maharashtra", "karnataka"])
    args = parser.parse_args()
    run(args.state)


if __name__ == "__main__":
    main()
