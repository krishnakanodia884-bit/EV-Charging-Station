"""
Step 04: Context Layers (National Highways, PM E-DRIVE Candidate Sites, Substations).

Builds:
1. National Highway corridor vectors (cached Overpass or documented NH spine fallback)
2. PM E-DRIVE priority candidate sites (>= 500 per state across fuel outlets,
   railway/metro stations, bus depots, toll plazas, wayside amenities, municipal parking)
3. Grid-readiness substation layer (synthetic proxy where DISCOM feeder capacity is private)
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd
import requests
from shapely.geometry import LineString, Point

from pipeline.config import INTERIM_DIR, PROCESSED_DIR, RAW_DIR, load_parameters, setup_logger, update_manifest

FALLBACK_CORRIDORS: dict[str, dict[str, dict[str, Any]]] = {
    "maharashtra": {
        "NH-48": {
            "name": "Mumbai - Pune - Satara - Kolhapur (NH-48)",
            "coords": [(72.8777, 19.0760), (73.1175, 18.9894), (73.4068, 18.7557), (73.8567, 18.5204), (73.9977, 17.6805), (74.2679, 17.2896), (74.2433, 16.7050), (74.3400, 16.4500)],
        },
        "NH-60": {
            "name": "Pune - Nashik - Dhule (NH-60)",
            "coords": [(73.8567, 18.5204), (73.9277, 18.8548), (74.2121, 19.5707), (73.7898, 19.9975), (74.5240, 20.5579), (74.7749, 20.9042)],
        },
        "NH-53": {
            "name": "Dhule - Jalgaon - Akola - Amravati - Nagpur - Gondia (NH-53)",
            "coords": [(74.7749, 20.9042), (75.5626, 21.0077), (76.4840, 20.8920), (77.0082, 20.7002), (77.7523, 20.9320), (78.6000, 21.1400), (79.0882, 21.1458), (79.6500, 21.1700), (80.1950, 21.1450)],
        },
        "NH-44": {
            "name": "Nagpur - Hinganghat - MH/TS Border (NH-44)",
            "coords": [(79.0882, 21.4000), (79.0882, 21.1458), (78.8380, 20.5470), (78.9500, 20.1200), (78.5500, 19.9500)],
        },
        "NH-65": {
            "name": "Pune - Indapur - Solapur - Omerga (NH-65)",
            "coords": [(73.8567, 18.5204), (74.5815, 18.4700), (75.0250, 18.1120), (75.9064, 17.6599), (76.6200, 17.8400)],
        },
        "NH-52": {
            "name": "Dhule - Chh. Sambhajinagar - Beed - Dharashiv - Solapur (NH-52)",
            "coords": [(74.7749, 20.9042), (75.0010, 20.4630), (75.3433, 19.8762), (75.7600, 18.9900), (76.0400, 18.1850), (75.9064, 17.6599), (75.7500, 17.2500)],
        },
        "NH-66": {
            "name": "Panvel - Mahad - Chiplun - Ratnagiri - Sawantwadi (NH-66 Coastal)",
            "coords": [(73.1175, 18.9894), (73.4210, 18.0820), (73.5160, 17.5320), (73.5300, 16.9940), (73.7150, 16.2650), (73.8200, 15.9050)],
        },
        "NH-160": {
            "name": "Thane - Nashik - Shirdi - Ahilyanagar - Satara - Sangli (NH-160)",
            "coords": [(72.9781, 19.2183), (73.7898, 19.9975), (74.4770, 19.7660), (74.7480, 19.0948), (74.5815, 18.4700), (73.9977, 17.6805), (74.5810, 16.8524)],
        },
        "NH-361": {
            "name": "Nagpur - Wardha - Yavatmal - Nanded - Latur - Tuljapur (NH-361)",
            "coords": [(79.0882, 21.1458), (78.6020, 20.7453), (78.1200, 20.3888), (77.3210, 19.1383), (76.5604, 18.4088), (76.0710, 18.0120)],
        },
        "NH-166": {
            "name": "Ratnagiri - Kolhapur - Sangli - Pandharpur - Solapur (NH-166)",
            "coords": [(73.3120, 16.9902), (74.2433, 16.7050), (74.5810, 16.8524), (75.3240, 17.6740), (75.9064, 17.6599)],
        },
        "NH-61": {
            "name": "Kalyan - Ahilyanagar - Pathardi - Parbhani - Nanded (NH-61)",
            "coords": [(73.1305, 19.2403), (74.7480, 19.0948), (75.1750, 19.1730), (76.7748, 19.2608), (77.3210, 19.1383)],
        },
        "NH-753A": {
            "name": "Chh. Sambhajinagar - Jalna - Buldhana - Malkapur (NH-753A)",
            "coords": [(75.3433, 19.8762), (75.8814, 19.8347), (76.1840, 20.5292), (76.2030, 20.8850)],
        },
        "NH-50": {
            "name": "Pune - Narayangaon - Sangamner - Nashik (NH-50)",
            "coords": [(73.8567, 18.5204), (73.9720, 19.1200), (74.2121, 19.5707), (73.7898, 19.9975)],
        },
        "NH-63": {
            "name": "Barshi - Latur - Udgir - Nanded Border (NH-63)",
            "coords": [(75.6920, 18.2340), (76.5604, 18.4088), (77.1180, 18.3940), (77.4500, 18.6200)],
        },
        "NE-6_Samruddhi": {
            "name": "Mumbai - Nashik - Chh. Sambhajinagar - Nagpur (Samruddhi Mahamarg NE-6)",
            "coords": [(73.1500, 19.3500), (73.6500, 19.6800), (74.4700, 19.7700), (75.3433, 19.8762), (75.8814, 19.8347), (76.9500, 20.3200), (77.9500, 20.7200), (78.6000, 20.8900), (79.0500, 21.0500)],
        },
    },
    "karnataka": {
        "NH-48": {
            "name": "Belagavi - Hubballi - Davanagere - Tumakuru - Bengaluru (NH-48)",
            "coords": [(74.4977, 15.8497), (75.1240, 15.3647), (75.9218, 14.4644), (76.4000, 14.2200), (77.1139, 13.3392), (77.5946, 12.9716), (77.8200, 12.7400)],
        },
        "NH-44": {
            "name": "Chikkaballapur - Bengaluru - Hosur Border (NH-44)",
            "coords": [(77.7300, 13.4350), (77.5946, 12.9716), (77.7800, 12.7600)],
        },
        "NH-75": {
            "name": "Mangaluru - Hassan - Bengaluru - Kolar (NH-75)",
            "coords": [(74.8560, 12.9141), (76.0996, 13.0033), (77.5946, 12.9716), (78.1290, 13.1360)],
        },
        "NH-275": {
            "name": "Bengaluru - Mandya - Mysuru (NH-275)",
            "coords": [(77.5946, 12.9716), (76.8951, 12.5218), (76.6394, 12.2958)],
        },
        "NH-50": {
            "name": "Vijayapura - Kalaburagi - Bidar Corridor (NH-50)",
            "coords": [(75.7100, 16.8302), (76.8343, 17.3297), (77.5199, 17.9104)],
        },
        "NH-66": {
            "name": "Karwar - Honnavar - Udupi - Mangaluru (NH-66 Coastal)",
            "coords": [(74.1240, 14.8136), (74.4439, 14.2798), (74.7421, 13.3409), (74.8560, 12.9141)],
        },
        "NH-69": {
            "name": "Honnavar - Shivamogga - Chitradurga - Kolar (NH-69)",
            "coords": [(74.4439, 14.2798), (75.5681, 13.9299), (76.3980, 14.2251), (77.8900, 13.4200)],
        },
        "NH-52": {
            "name": "Solapur Border - Vijayapura - Bagalkot - Hubballi - Ankola (NH-52)",
            "coords": [(75.7100, 16.8302), (75.6960, 16.1725), (75.1240, 15.3647), (74.3030, 14.6610)],
        },
        "NH-150A": {
            "name": "Ballari - Challakere - Hiriyur - Chikkamagaluru (NH-150A)",
            "coords": [(76.9214, 15.1394), (76.6520, 14.3120), (76.6150, 13.9440), (75.7720, 13.3161)],
        },
        "NH-169": {
            "name": "Mangaluru - Karkala - Shivamogga (NH-169)",
            "coords": [(74.8560, 12.9141), (75.0020, 13.2150), (75.5681, 13.9299)],
        },
    },
}

PM_EDRIVE_CATEGORIES = [
    "public_fuel_outlet",
    "municipal_parking",
    "bus_depot",
    "railway_metro_station",
    "highway_wayside_amenity",
    "toll_plaza",
]


def _norm_nh_ref(raw_ref: str) -> str:
    s = raw_ref.upper().replace(" ", "").replace("_", "-")
    if s.startswith("NH") and not s.startswith("NH-"):
        s = "NH-" + s[2:]
    if s.startswith("NE") and not s.startswith("NE-"):
        s = "NE-" + s[2:]
    return s


def _build_corridors(state_key: str, bbox: tuple[float, float, float, float], fetch_live: bool, logger) -> gpd.GeoDataFrame:
    cache_path = RAW_DIR / f"{state_key}_nh_corridors.geojson"
    fallback_spec = FALLBACK_CORRIDORS[state_key]
    osm_rows_by_ref: dict[str, list[dict[str, Any]]] = {}

    if cache_path.exists() and not fetch_live:
        cached = gpd.read_file(cache_path).to_crs("EPSG:4326")
        if not cached.empty and "source" in cached.columns:
            return cached

    if fetch_live:
        south, west, north, east = bbox
        query = (
            f'[out:json][timeout:60];way["highway"~"^(motorway|trunk|primary)$"]'
            f'["ref"~"^(NH|NE)"]({south},{west},{north},{east});out geom;'
        )
        for endpoint in ("https://overpass-api.de/api/interpreter", "https://overpass.private.coffee/api/interpreter"):
            try:
                resp = requests.post(endpoint, data={"data": query}, headers={"User-Agent": "EVInfraMapIndia/1.0"}, timeout=60)
                resp.raise_for_status()
                now = datetime.now(timezone.utc).isoformat()
                for el in resp.json().get("elements", []):
                    geom = el.get("geometry") or []
                    tags = el.get("tags") or {}
                    raw_refs = [x.strip() for x in str(tags.get("ref", "")).replace(",", ";").split(";") if x.strip()]
                    if len(geom) < 2:
                        continue
                    ls = LineString([(pt["lon"], pt["lat"]) for pt in geom])
                    for r_raw in raw_refs:
                        rn = _norm_nh_ref(r_raw)
                        # Match against configured corridor keys (e.g. NE-6 maps to NE-6_Samruddhi)
                        matched_key = next((k for k in fallback_spec if k.upper().startswith(rn) or rn.startswith(k.split("_")[0].upper())), None)
                        if matched_key:
                            osm_rows_by_ref.setdefault(matched_key, []).append({
                                "corridor_ref": matched_key,
                                "corridor_name": fallback_spec[matched_key]["name"],
                                "source": "osm_overpass",
                                "data_origin": "observed",
                                "retrieved_at": now,
                                "geometry": ls,
                            })
                if osm_rows_by_ref:
                    break
            except Exception as exc:
                logger.warning("Overpass NH fetch (%s) failed (%s); keeping per-corridor fallback.", endpoint, exc)

    now = datetime.now(timezone.utc).isoformat()
    rows: list[dict[str, Any]] = []
    for ref, meta in fallback_spec.items():
        if ref in osm_rows_by_ref:
            rows.extend(osm_rows_by_ref[ref])
        else:
            rows.append({
                "corridor_ref": ref,
                "corridor_name": meta["name"],
                "source": "morth_nhai_waypoint_fallback",
                "data_origin": "modelled",
                "retrieved_at": now,
                "geometry": LineString(meta["coords"]),
            })

    gdf = gpd.GeoDataFrame(rows, crs="EPSG:4326")
    if osm_rows_by_ref:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        gdf.to_file(cache_path, driver="GeoJSON")
    logger.info("[%s] Corridor geometry sources: %s", state_key, gdf.groupby("corridor_ref")["source"].first().value_counts().to_dict())
    return gdf


def _build_substations(districts_gdf: gpd.GeoDataFrame, corridors_gdf: gpd.GeoDataFrame, seed: int) -> gpd.GeoDataFrame:
    """Build substation proxy points at district hubs + NH corridor nodes (tagged synthetic)."""
    rng = np.random.default_rng(seed)
    utm = "EPSG:32643"
    cents = districts_gdf.to_crs(utm).geometry.centroid.to_crs("EPSG:4326")
    now = datetime.now(timezone.utc).isoformat()
    rows = []

    for idx, row in districts_gdf.iterrows():
        c = cents.iloc[idx]
        # Primary district substation + 2 secondary feeder nodes
        for k in range(3):
            dx = 0.0 if k == 0 else float(rng.uniform(-0.18, 0.18))
            dy = 0.0 if k == 0 else float(rng.uniform(-0.18, 0.18))
            rows.append({
                "substation_id": f"sub_{row['district'][:4].lower()}_{k+1}",
                "district": row["district"],
                "voltage_kv": 132 if k == 0 else 33,
                "synthetic_capacity_mva": float(rng.choice([25.0, 50.0, 100.0])),
                "data_origin": "synthetic",
                "retrieved_at": now,
                "geometry": Point(float(c.x) + dx, float(c.y) + dy),
            })

    for _, crow in corridors_gdf.iterrows():
        line = crow.geometry
        for frac in (0.2, 0.5, 0.8):
            pt = line.interpolate(frac, normalized=True)
            rows.append({
                "substation_id": f"sub_{crow['corridor_ref']}_{int(frac*10)}",
                "district": "corridor",
                "voltage_kv": 132,
                "synthetic_capacity_mva": 50.0,
                "data_origin": "synthetic",
                "retrieved_at": now,
                "geometry": pt,
            })
    return gpd.GeoDataFrame(rows, crs="EPSG:4326")


def _build_candidate_sites(
    state_key: str,
    districts_gdf: gpd.GeoDataFrame,
    h3_grid: gpd.GeoDataFrame,
    corridors_gdf: gpd.GeoDataFrame,
    substations_gdf: gpd.GeoDataFrame,
    seed: int,
) -> gpd.GeoDataFrame:
    """Build >= 500 PM E-DRIVE priority candidate sites combining PSU hubs, H3 nodes & corridor nodes."""
    rng = np.random.default_rng(seed)
    now = datetime.now(timezone.utc).isoformat()
    utm = "EPSG:32643"
    rows: list[dict[str, Any]] = []

    # 1. Include observed PSU / govt fuel-station locations from MHI PDF as priority fuel-outlet hubs if present
    mhi_cache = INTERIM_DIR / f"mhi_pcs_{state_key}.parquet"
    if mhi_cache.exists():
        mhi = pd.read_parquet(mhi_cache).sort_values(["latitude", "longitude", "name"]).reset_index(drop=True)
        psu = mhi[mhi["operator"].astype(str).str.contains("IOCL|BPCL|HPCL|MSEDCL|KSRTC|BESCOM|BHEL", case=False, na=False)].head(250)
        for i, r in psu.iterrows():
            op_up = str(r["operator"]).upper()
            rows.append({
                "candidate_id": f"cand_psu_{i}",
                "site_name": str(r["name"])[:80],
                "site_category": "bus_depot" if "KSRTC" in op_up else "public_fuel_outlet",
                "district": None,
                "latitude": float(r["latitude"]),
                "longitude": float(r["longitude"]),
                "h3_res8": None,
                "data_origin": "observed",
                "retrieved_at": now,
                "geometry": Point(float(r["longitude"]), float(r["latitude"])),
            })

    # 2. Sample uncovered / urban H3 cells deterministically across every district
    h3_sorted = h3_grid.sort_values(["district", "h3_res8"]).reset_index(drop=True)
    for idx_h, (_, h) in enumerate(h3_sorted.iterrows()):
        cat = str(rng.choice(["municipal_parking", "public_fuel_outlet", "railway_metro_station", "bus_depot"], p=[0.40, 0.35, 0.15, 0.10]))
        h3_tag = str(h["h3_res8"])[4:9].upper()
        rows.append({
            "candidate_id": f"cand_h3_{h['h3_res8']}",
            "site_name": f"{h['district']} {cat.replace('_', ' ').title()} ({h3_tag})",
            "site_category": cat,
            "district": h["district"],
            "latitude": float(h["latitude"]),
            "longitude": float(h["longitude"]),
            "h3_res8": h["h3_res8"],
            "data_origin": "modelled",
            "retrieved_at": now,
            "geometry": Point(float(h["longitude"]), float(h["latitude"])),
        })

    # 3. Corridor wayside amenities & toll plazas every ~15 km along NH spines
    corr_utm = corridors_gdf.to_crs(utm)
    for _, crow in corr_utm.iterrows():
        n_pts = max(int(crow.geometry.length / 15000.0), 4)
        for k in range(1, n_pts):
            pt_utm = crow.geometry.interpolate(k / n_pts, normalized=True)
            pt_wgs = gpd.GeoSeries([pt_utm], crs=utm).to_crs("EPSG:4326").iloc[0]
            cat = "toll_plaza" if k % 3 == 0 else "highway_wayside_amenity"
            rows.append({
                "candidate_id": f"cand_nh_{crow['corridor_ref']}_{k}",
                "site_name": f"{crow['corridor_ref']} {cat.replace('_', ' ').title()} km {int(k * crow.geometry.length / (n_pts * 1000))}",
                "site_category": cat,
                "district": None,
                "latitude": float(pt_wgs.y),
                "longitude": float(pt_wgs.x),
                "h3_res8": None,
                "data_origin": "modelled",
                "retrieved_at": now,
                "geometry": pt_wgs,
            })

    cand_gdf = gpd.GeoDataFrame(rows, crs="EPSG:4326")
    # Spatial join to fill missing districts
    joined = gpd.sjoin(cand_gdf, districts_gdf[["district", "geometry"]], how="inner", predicate="within").drop(columns=["index_right"])
    joined["district"] = joined["district_left"].fillna(joined["district_right"])
    joined = joined.drop(columns=["district_left", "district_right"])

    # Compute nearest substation distance (km) in EPSG:32643
    cand_utm = joined.to_crs(utm)
    sub_utm = substations_gdf.to_crs(utm)
    nearest = gpd.sjoin_nearest(cand_utm, sub_utm[["substation_id", "geometry"]], how="left", distance_col="dist_m").drop(columns=["index_right"])
    # Deduplicate if ties
    nearest = nearest[~nearest.index.duplicated(keep="first")]
    joined["nearest_substation_km"] = np.round(nearest["dist_m"].to_numpy() / 1000.0, 2)
    joined["grid_readiness_score"] = np.round(np.clip(100.0 - joined["nearest_substation_km"] * 3.5, 10.0, 100.0), 1)
    joined["grid_origin"] = "synthetic"
    return joined.reset_index(drop=True)


def run(state_key: str = "maharashtra", fetch_live: bool = False) -> None:
    logger = setup_logger("04_context_layers")
    params = load_parameters()
    state_cfg = params["states"][state_key]
    bbox = tuple(state_cfg["bbox"])
    seed = int(params["meta"]["random_seed"])

    if state_key == "maharashtra":
        out_dir = PROCESSED_DIR
        dist_path = PROCESSED_DIR / "mh_district_baseline.parquet"
        h3_path = PROCESSED_DIR / "h3_urban_cells_maharashtra.parquet"
    else:
        out_dir = PROCESSED_DIR / state_key
        dist_path = out_dir / "ka_district_baseline.parquet"
        h3_path = out_dir / f"h3_urban_cells_{state_key}.parquet"

    districts_gdf = gpd.read_parquet(dist_path).to_crs("EPSG:4326")
    h3_grid = gpd.read_parquet(h3_path).to_crs("EPSG:4326")

    corridors_gdf = _build_corridors(state_key, bbox, fetch_live, logger)  # type: ignore[arg-type]
    substations_gdf = _build_substations(districts_gdf, corridors_gdf, seed)
    candidates_gdf = _build_candidate_sites(state_key, districts_gdf, h3_grid, corridors_gdf, substations_gdf, seed)

    # District-level substation proximity & highway exposure
    utm = params["meta"]["crs_metric_west"]
    dist_utm = districts_gdf.to_crs(utm)
    corr_utm = corridors_gdf.to_crs(utm)
    sub_utm = substations_gdf.to_crs(utm)

    nh_km = []
    sub_cnt = []
    for _, drow in dist_utm.iterrows():
        inter_len = sum(geom.intersection(drow.geometry).length for geom in corr_utm.geometry)
        nh_km.append(round(inter_len / 1000.0, 1))
        sub_cnt.append(int(sub_utm.geometry.within(drow.geometry).sum()))

    urban_cfg = params["urban_extent"]
    metro_kws = [k.lower() for k in urban_cfg["metro_keywords"]]
    urban_share = np.where(
        districts_gdf["district"].str.lower().apply(lambda s: any(kw in s for kw in metro_kws)),
        float(urban_cfg["proxy_urban_share_metro"]),
        float(urban_cfg["proxy_urban_share_default"]),
    )
    urban_area_km2 = np.round(districts_gdf["area_km2"].to_numpy(dtype=float) * urban_share, 1)

    ctx_df = pd.DataFrame({
        "district": districts_gdf["district"],
        "nh_corridor_km": nh_km,
        "substation_proxy_count": sub_cnt,
        "urban_share_proxy": np.round(urban_share, 3),
        "urban_area_proxy_km2": urban_area_km2,
        "grid_readiness_proxy": np.round(np.clip(45.0 + np.array(sub_cnt) * 8.0 + (districts_gdf["total_ev"] / districts_gdf["total_ev"].max()) * 25.0, 20.0, 98.0), 1),
        "context_data_origin": "modelled",
    })

    p_corr = out_dir / f"nh_corridors_{state_key}.parquet"
    p_sub = out_dir / f"substations_{state_key}.parquet"
    p_cand = out_dir / f"candidate_sites_{state_key}.parquet"
    p_ctx = out_dir / f"district_context_{state_key}.parquet"

    corridors_gdf.to_parquet(p_corr, index=False)
    substations_gdf.to_parquet(p_sub, index=False)
    candidates_gdf.to_parquet(p_cand, index=False)
    ctx_df.to_parquet(p_ctx, index=False)

    update_manifest(
        f"04_context_layers_{state_key}",
        [dist_path, h3_path],
        [p_corr, p_sub, p_cand, p_ctx],
        {"corridors": len(corridors_gdf), "substations": len(substations_gdf), "candidate_sites": len(candidates_gdf)},
    )
    logger.info(
        "[%s] Context layers built: %d NH corridors, %d substations (synthetic), %d candidate sites",
        state_key, len(corridors_gdf), len(substations_gdf), len(candidates_gdf)
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Build NH corridors, candidate sites, and substation context layers.")
    parser.add_argument("--state", default="maharashtra", choices=["maharashtra", "karnataka"])
    parser.add_argument("--fetch-live", action="store_true")
    args = parser.parse_args()
    run(args.state, fetch_live=args.fetch_live)


if __name__ == "__main__":
    main()
