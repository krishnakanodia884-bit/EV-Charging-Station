"""
Step 11: Export Frozen Multi-State Offline Demo Snapshot Bundle.

Writes frozen GeoJSON & JSON payloads into `snapshot/` (single canonical location,
eliminating duplicate JSON bundles in `frontend/`) supporting both Maharashtra and
Karnataka in `?demo=offline` mode.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import geopandas as gpd
import pandas as pd

from pipeline.config import PROCESSED_DIR, SNAPSHOT_DIR, load_parameters, setup_logger, update_manifest


def _build_state_payload(state_key: str, params: dict[str, Any], tata_all: pd.DataFrame) -> dict[str, Any]:
    prefix = "mh" if state_key == "maharashtra" else "ka"
    base_dir = PROCESSED_DIR if state_key == "maharashtra" else PROCESSED_DIR / state_key
    state_name = str(params["states"][state_key]["name"])

    districts_gj = json.loads((base_dir / f"{prefix}_district_scored.geojson").read_text(encoding="utf-8"))
    corridors_gj = json.loads((base_dir / f"{prefix}_corridor_gaps.geojson").read_text(encoding="utf-8"))
    sites_gj = json.loads((base_dir / f"{prefix}_mclp_sites.geojson").read_text(encoding="utf-8"))
    chargers_gdf = gpd.read_parquet(base_dir / f"chargers_enriched_{state_key}.parquet").to_crs("EPSG:4326")
    # Keep compact charger GeoJSON fields for lightweight offline bundle
    keep_cols = [c for c in ("station_uid", "name", "operator", "district", "charger_count", "power_class", "max_power_kw", "sources", "confidence_score", "data_origin", "geometry") if c in chargers_gdf.columns]
    chargers_gj = json.loads(chargers_gdf[keep_cols].to_json())

    tata_st = tata_all[tata_all["state_raw"].astype(str).str.lower().eq(state_name.lower()) & (tata_all["access_type"] == "public")].copy()
    tata_gj = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [float(r["longitude"]), float(r["latitude"])]},
                "properties": {
                    "name": str(r["name"]),
                    "city": str(r["city_raw"]),
                    "status": str(r["status_norm"]),
                    "connectors": int(r["charger_count"]),
                    "source": "Tata CPO Validation (Isolated)",
                    "data_origin": "observed",
                },
            }
            for _, r in tata_st.iterrows()
        ],
    }

    fc_df = pd.read_parquet(base_dir / f"{prefix}_forecast_fy30.parquet")
    req_df = pd.read_parquet(base_dir / f"{prefix}_requirements_fy30.parquet")
    corr_sum = pd.read_parquet(base_dir / f"{prefix}_corridor_summary.parquet")

    return {
        "state": state_key,
        "districts": districts_gj,
        "chargers": chargers_gj,
        "corridors": corridors_gj,
        "corridor_summary": corr_sum.to_dict(orient="records"),
        "sites": sites_gj,
        "tata": tata_gj,
        "forecast": fc_df.to_dict(orient="records"),
        "requirements": req_df.to_dict(orient="records"),
        "counts": {
            "districts": len(districts_gj["features"]),
            "open_public_chargers": len(chargers_gj["features"]),
            "corridor_segments": len(corridors_gj["features"]),
            "mclp_sites": len(sites_gj["features"]),
            "tata_public": len(tata_gj["features"]),
        },
    }


def run() -> Path:
    logger = setup_logger("11_export_snapshot")
    params = load_parameters()
    SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
    tata_all = gpd.read_parquet(PROCESSED_DIR / "tata_benchmark_clean.parquet")

    mh_payload = _build_state_payload("maharashtra", params, tata_all)
    states_map: dict[str, Any] = {"maharashtra": mh_payload}
    if (PROCESSED_DIR / "karnataka" / "ka_district_scored.geojson").exists():
        states_map["karnataka"] = _build_state_payload("karnataka", params, tata_all)

    meta_payload: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "schema_version": params["meta"]["schema_version"],
        "available_states": list(states_map.keys()),
        "ahp_criteria": params["ahp"]["criteria"],
        "ahp_weights_note": "Computed via principal eigenvector with CR < 0.10",
        "norms": params["norms"],
        "scenarios": params["forecast"]["scenarios"],
        "counts": mh_payload["counts"],
    }

    # Include top-level MH fields for backward compatibility + `states` for multi-state offline mode
    bundle = {
        "meta": meta_payload,
        "states": states_map,
        "districts": mh_payload["districts"],
        "chargers": mh_payload["chargers"],
        "corridors": mh_payload["corridors"],
        "corridor_summary": mh_payload["corridor_summary"],
        "sites": mh_payload["sites"],
        "tata": mh_payload["tata"],
        "forecast": mh_payload["forecast"],
        "requirements": mh_payload["requirements"],
    }

    snap_bundle = SNAPSHOT_DIR / "offline_snapshot.json"
    snap_bundle.write_text(json.dumps(bundle), encoding="utf-8")
    (SNAPSHOT_DIR / "offline_snapshot.js").write_text(f"window.__OFFLINE_SNAPSHOT__ = {json.dumps(bundle)};", encoding="utf-8")
    (SNAPSHOT_DIR / "mh_district_scored.geojson").write_text(json.dumps(mh_payload["districts"]), encoding="utf-8")
    (SNAPSHOT_DIR / "mh_corridor_gaps.geojson").write_text(json.dumps(mh_payload["corridors"]), encoding="utf-8")
    (SNAPSHOT_DIR / "mh_mclp_sites.geojson").write_text(json.dumps(mh_payload["sites"]), encoding="utf-8")
    (SNAPSHOT_DIR / "tata_mh_overlay.geojson").write_text(json.dumps(mh_payload["tata"]), encoding="utf-8")

    update_manifest("11_export_snapshot", [], [snap_bundle], {"states": list(states_map.keys()), **mh_payload["counts"]})
    logger.info("Exported multi-state offline snapshot (%.1f KB) -> %s", snap_bundle.stat().st_size / 1024.0, snap_bundle)
    return snap_bundle


if __name__ == "__main__":
    run()
