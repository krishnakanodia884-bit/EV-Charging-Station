"""Health & metadata endpoints."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter

from backend.schemas import HealthResponse, MetaResponse
from backend.services.data_store import STORE

router = APIRouter(prefix="/api", tags=["meta"])


@router.get("/health", response_model=HealthResponse)
def health(state: Literal["maharashtra", "karnataka"] = "maharashtra") -> HealthResponse:
    bundle = STORE.get_state(state)
    return HealthResponse(
        status="ok",
        districts_loaded=len(bundle.districts_geojson.get("features", [])),
        chargers_loaded=len(bundle.chargers_geojson.get("features", [])),
        corridor_segments_loaded=len(bundle.corridors_geojson.get("features", [])),
        mclp_sites_loaded=len(bundle.sites_geojson.get("features", [])),
        tata_public_mh_loaded=len(bundle.tata_geojson.get("features", [])),
        ahp_consistency_ratio=STORE.ahp_cr,
    )


@router.get("/meta", response_model=MetaResponse)
def meta(state: Literal["maharashtra", "karnataka"] = "maharashtra") -> MetaResponse:
    p = STORE.params
    return MetaResponse(
        schema_version=str(p["meta"]["schema_version"]),
        updated_at=str(p["meta"]["updated_at"]),
        ahp_criteria=list(p["ahp"]["criteria"]),
        ahp_default_weights=STORE.ahp_weights,
        ahp_consistency_ratio=STORE.ahp_cr,
        norms=p["norms"],
        scenarios=p["forecast"]["scenarios"],
        data_origins={
            "available_states": ", ".join(STORE.states.keys()),
            "vahan_district": "observed (58 MH RTOs -> 35 districts; KA modelled ADM2 split)",
            "vehicle_class_split": "modelled (bounded non-charger covariate RAS anchored to state JMK/VAHAN mix)",
            "chargers_master": "observed (OCM + OSM + MHI official PDF; ER multi-source)",
            "tata_overlay": "observed (isolated validation benchmark)",
            "urban_h3_grid": "modelled (area/hub proxy)",
            "nh_corridors": "modelled (MoRTH/NHAI NH spine waypoints across 15 MH / 10 KA corridors)",
            "grid_readiness": "synthetic (substation-distance proxy)",
            "forecast_fy30": "modelled (single aggregate state S-curve + ETS backtest, PM E-DRIVE bands)",
        },
        manifest=STORE.manifest,
    )
