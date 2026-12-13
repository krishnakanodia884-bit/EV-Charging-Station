"""
Step 01b: Clean Tata Power EZ Charge Benchmark Snapshot (Validation Only).

Reads raw Tata CPO CSV from data/raw/ or EV_OOP_Project/, filters invalid
coordinates and test/dummy entries, normalizes access_type and status_norm,
and writes an isolated validation layer (never merged into the master layer).
"""

from __future__ import annotations

import argparse
import re
from datetime import datetime, timezone
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.geometry import Point

from pipeline.config import PROCESSED_DIR, RAW_DIR, ROOT_DIR, setup_logger, update_manifest

PRIVATE_TAG_RE = re.compile(r"\(\s*private\s+charger[^)]*\)", re.IGNORECASE)
TEST_NAME_RE = re.compile(r"\b(?:test|testing|dummy|demo|ubc\s+testing)\b", re.IGNORECASE)


def clean_tata_benchmark(raw_csv: Path | None = None, out_path: Path = PROCESSED_DIR / "tata_benchmark_clean.parquet") -> gpd.GeoDataFrame:
    logger = setup_logger("01b_clean_tata_benchmark")
    if raw_csv is None:
        candidates = [
            RAW_DIR / "tata_ev_stations.csv",
            ROOT_DIR / "archive" / "EV_OOP_Project" / "tata_ev_stations.csv",
            ROOT_DIR / "EV_OOP_Project" / "tata_ev_stations.csv",
        ]
        raw_csv = next((p for p in candidates if p.exists()), None)
    if raw_csv is None or not raw_csv.exists():
        if out_path.exists():
            logger.warning("Tata CSV not found; reusing cached %s", out_path)
            return gpd.read_parquet(out_path)
        raise FileNotFoundError("tata_ev_stations.csv not found in data/raw/ or EV_OOP_Project/.")

    df = pd.read_csv(raw_csv)
    df["name"] = (
        df["station_name"]
        .astype(str)
        .str.replace(r"[\r\n]+", " ", regex=True)
        .str.replace(r"\s+", " ", regex=True)
        .str.strip()
    )
    df = df[
        df["coordinates.latitude"].between(6.0, 38.0)
        & df["coordinates.longitude"].between(68.0, 98.0)
        & ~df["name"].str.contains(TEST_NAME_RE, na=False)
    ].copy()

    is_restricted = df["limitedAccessCharger"].astype(bool) | df["name"].str.contains(PRIVATE_TAG_RE, na=False)
    status_map = {
        "AVAILABLE": "operational",
        "CHARGING": "operational",
        "OUTOFORDER": "non_operational",
    }

    out = pd.DataFrame(
        {
            "source_record_id": "tata_" + df["id"].astype(str),
            "station_code": df["station_code"].astype(str),
            "source": "tata_ez_charge_snapshot",
            "layer_role": "validation_benchmark",
            "record_unit": "station",
            "charger_count": df["connector_count"].astype(int),
            "auto_charge_connectors": df["auto_charge_connector_count"].astype(int),
            "name": df["name"],
            "operator": "Tata Power EZ Charge",
            "latitude": df["coordinates.latitude"].astype(float),
            "longitude": df["coordinates.longitude"].astype(float),
            "state_raw": df["state"].astype(str).str.strip(),
            "city_raw": df["city"].astype(str).str.strip().str.title(),
            "connector_types": "Unknown",
            "max_power_kw": np.nan,
            "power_class": "unknown",
            "access_type": is_restricted.map({True: "restricted_private", False: "public"}),
            "status_raw": df["station_status"],
            "status_norm": df["station_status"].map(status_map).fillna("unknown"),
            "retrieved_at": datetime.now(timezone.utc).isoformat(),
            "data_origin": "observed",
        }
    )

    gdf = gpd.GeoDataFrame(out, geometry=[Point(xy) for xy in zip(out["longitude"], out["latitude"])], crs="EPSG:4326")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    gdf.to_parquet(out_path, index=False)
    update_manifest("01b_clean_tata_benchmark", [raw_csv], [out_path], {"rows": len(gdf)})
    logger.info("Saved %d clean Tata benchmark rows -> %s", len(gdf), out_path)
    return gdf


def main() -> None:
    parser = argparse.ArgumentParser(description="Clean Tata benchmark CSV (validation layer only).")
    parser.add_argument("--input", type=Path, default=None)
    parser.add_argument("--output", type=Path, default=PROCESSED_DIR / "tata_benchmark_clean.parquet")
    args = parser.parse_args()
    clean_tata_benchmark(args.input, args.output)


if __name__ == "__main__":
    main()
