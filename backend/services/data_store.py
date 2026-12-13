"""In-memory multi-state artifact store for fast (<300 ms) API responses."""

from __future__ import annotations

import gc
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd
from fastapi import HTTPException

from backend.schemas import REQUIRED_DISTRICT_COLUMNS
from pipeline.config import PROCESSED_DIR, load_parameters

SAATY_RI = {1: 0.0, 2: 0.0, 3: 0.58, 4: 0.90, 5: 1.12, 6: 1.24, 7: 1.32, 8: 1.41, 9: 1.45}


def _ahp_eigenvector(matrix: list[list[float]], max_cr: float) -> tuple[list[float], float]:
    A = np.array(matrix, dtype=float)
    n = A.shape[0]
    eigvals, eigvecs = np.linalg.eig(A)
    idx = int(np.argmax(eigvals.real))
    lmax = float(eigvals[idx].real)
    vec = np.abs(eigvecs[:, idx].real)
    w = (vec / vec.sum()).tolist()
    ci = (lmax - n) / max(n - 1, 1)
    cr = ci / SAATY_RI.get(n, 1.49) if n > 2 else 0.0
    if cr >= max_cr:
        raise ValueError(f"AHP CR {cr:.4f} exceeds {max_cr}")
    return [round(float(x), 4) for x in w], round(float(cr), 4)


@dataclass
class StateBundle:
    state_key: str
    districts_geojson: dict[str, Any] = field(default_factory=lambda: {"type": "FeatureCollection", "features": []})
    chargers_geojson: dict[str, Any] = field(default_factory=lambda: {"type": "FeatureCollection", "features": []})
    h3_df: pd.DataFrame = field(default_factory=pd.DataFrame)
    h3_geojson: dict[str, Any] = field(default_factory=lambda: {"type": "FeatureCollection", "features": []})
    corridors_geojson: dict[str, Any] = field(default_factory=lambda: {"type": "FeatureCollection", "features": []})
    corridor_summary: list[dict[str, Any]] = field(default_factory=list)
    sites_geojson: dict[str, Any] = field(default_factory=lambda: {"type": "FeatureCollection", "features": []})
    tata_geojson: dict[str, Any] = field(default_factory=lambda: {"type": "FeatureCollection", "features": []})
    forecast_df: pd.DataFrame = field(default_factory=pd.DataFrame)
    requirements_df: pd.DataFrame = field(default_factory=pd.DataFrame)


class DataStore:
    """Singleton in-memory multi-state cache loaded on FastAPI lifespan startup."""

    def __init__(self) -> None:
        self.params: dict[str, Any] = {}
        self.ahp_weights: dict[str, float] = {}
        self.ahp_cr: float = 0.0
        self.states: dict[str, StateBundle] = {}
        self.manifest: dict[str, Any] = {}

    def _load_state_bundle(self, state_key: str, tata_all: pd.DataFrame | None) -> StateBundle:
        bundle = StateBundle(state_key=state_key)
        prefix = "mh" if state_key == "maharashtra" else "ka"
        base_dir = PROCESSED_DIR if state_key == "maharashtra" else PROCESSED_DIR / state_key
        state_name = str(self.params["states"][state_key]["name"])

        dist_gj_path = base_dir / f"{prefix}_district_scored.geojson"
        if dist_gj_path.exists():
            data = json.loads(dist_gj_path.read_text(encoding="utf-8"))
            if data.get("features"):
                props = data["features"][0]["properties"]
                missing = [c for c in REQUIRED_DISTRICT_COLUMNS if c not in props]
                if missing:
                    raise ValueError(f"{state_key} District GeoJSON missing required schema columns: {missing}")
            bundle.districts_geojson = data

        chg_path = base_dir / f"chargers_enriched_{state_key}.parquet"
        if chg_path.exists():
            chg = gpd.read_parquet(chg_path).to_crs("EPSG:4326")
            bundle.chargers_geojson = json.loads(chg.to_json())

        corr_gj_path = base_dir / f"{prefix}_corridor_gaps.geojson"
        if corr_gj_path.exists():
            bundle.corridors_geojson = json.loads(corr_gj_path.read_text(encoding="utf-8"))

        corr_sum_path = base_dir / f"{prefix}_corridor_summary.parquet"
        if corr_sum_path.exists():
            bundle.corridor_summary = pd.read_parquet(corr_sum_path).to_dict(orient="records")

        sites_gj_path = base_dir / f"{prefix}_mclp_sites.geojson"
        if sites_gj_path.exists():
            bundle.sites_geojson = json.loads(sites_gj_path.read_text(encoding="utf-8"))

        if tata_all is not None and not tata_all.empty:
            tdf = tata_all[
                tata_all["state_raw"].astype(str).str.lower().eq(state_name.lower())
                & (tata_all["access_type"] == "public")
            ]
            features = [
                {
                    "type": "Feature",
                    "geometry": {
                        "type": "Point",
                        "coordinates": [float(r["longitude"]), float(r["latitude"])],
                    },
                    "properties": {
                        "name": str(r["name"]),
                        "city": str(r["city_raw"]),
                        "status": str(r["status_norm"]),
                        "connectors": int(r["charger_count"]),
                        "source": "Tata CPO Validation (Isolated — Never Merged)",
                        "layer_role": "validation_only",
                        "data_origin": "observed",
                    },
                }
                for _, r in tdf.dropna(subset=["latitude", "longitude"]).iterrows()
            ]
            bundle.tata_geojson = {"type": "FeatureCollection", "features": features}

        fc_path = base_dir / f"{prefix}_forecast_fy30.parquet"
        if fc_path.exists():
            bundle.forecast_df = pd.read_parquet(fc_path)

        req_path = base_dir / f"{prefix}_requirements_fy30.parquet"
        if req_path.exists():
            bundle.requirements_df = pd.read_parquet(req_path)

        return bundle

    def load(self) -> None:
        self.params = load_parameters()
        criteria = self.params["ahp"]["criteria"]
        weights, cr = _ahp_eigenvector(
            self.params["ahp"]["pairwise_matrix"],
            float(self.params["ahp"]["max_consistency_ratio"]),
        )
        self.ahp_weights = dict(zip(criteria, weights))
        self.ahp_cr = cr

        tata_path = PROCESSED_DIR / "tata_benchmark_clean.parquet"
        tata_all = pd.read_parquet(tata_path) if tata_path.exists() else None

        self.states = {}
        for sk in ("maharashtra", "karnataka"):
            if sk in self.params.get("states", {}):
                self.states[sk] = self._load_state_bundle(sk, tata_all)

        man_path = PROCESSED_DIR / "_manifest.json"
        if man_path.exists():
            self.manifest = json.loads(man_path.read_text(encoding="utf-8"))
        gc.collect()

    def get_h3_geojson(self, state: str = "maharashtra") -> dict[str, Any]:
        bundle = self.get_state(state)
        if not bundle.h3_geojson.get("features"):
            key = bundle.state_key
            base_dir = PROCESSED_DIR if key == "maharashtra" else PROCESSED_DIR / key
            h3_path = base_dir / f"h3_urban_cells_{key}.parquet"
            if h3_path.exists():
                h3_gdf = gpd.read_parquet(h3_path).to_crs("EPSG:4326")
                bundle.h3_geojson = json.loads(h3_gdf.to_json())
                del h3_gdf
                gc.collect()
        return bundle.h3_geojson

    def get_state(self, state: str = "maharashtra") -> StateBundle:
        key = state.strip().lower()
        if key not in self.states:
            raise HTTPException(status_code=404, detail=f"Unknown or unloaded state '{state}'. Available: {list(self.states)}")
        return self.states[key]

    @property
    def districts_geojson(self) -> dict[str, Any]:
        return self.get_state("maharashtra").districts_geojson

    @property
    def chargers_geojson(self) -> dict[str, Any]:
        return self.get_state("maharashtra").chargers_geojson

    @property
    def h3_df(self) -> pd.DataFrame:
        return self.get_state("maharashtra").h3_df

    @property
    def h3_geojson(self) -> dict[str, Any]:
        return self.get_state("maharashtra").h3_geojson

    @property
    def corridors_geojson(self) -> dict[str, Any]:
        return self.get_state("maharashtra").corridors_geojson

    @property
    def corridor_summary(self) -> list[dict[str, Any]]:
        return self.get_state("maharashtra").corridor_summary

    @property
    def sites_geojson(self) -> dict[str, Any]:
        return self.get_state("maharashtra").sites_geojson

    @property
    def tata_geojson(self) -> dict[str, Any]:
        return self.get_state("maharashtra").tata_geojson

    @property
    def forecast_df(self) -> pd.DataFrame:
        return self.get_state("maharashtra").forecast_df

    @property
    def requirements_df(self) -> pd.DataFrame:
        return self.get_state("maharashtra").requirements_df


STORE = DataStore()
