"""Charger master layer & isolated Tata benchmark overlay endpoints."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Query

from backend.services.data_store import STORE

router = APIRouter(prefix="/api", tags=["chargers"])


@router.get("/chargers")
def get_chargers(
    bbox: str | None = Query(default=None, description="west,south,east,north"),
    district: str | None = None,
    operator: str | None = None,
    min_kw: float | None = Query(default=None, ge=0),
    source: str | None = None,
    min_conf: float = Query(default=0.0, ge=0.0, le=1.0),
    limit: int = Query(default=1000, ge=1, le=5000),
    offset: int = Query(default=0, ge=0),
    state: Literal["maharashtra", "karnataka"] = "maharashtra",
) -> dict[str, Any]:
    features = STORE.get_state(state).chargers_geojson.get("features", [])
    bounds: tuple[float, float, float, float] | None = None
    if bbox:
        parts = [float(x.strip()) for x in bbox.split(",")]
        if len(parts) == 4:
            bounds = (parts[0], parts[1], parts[2], parts[3])

    out = []
    for feat in features:
        p = feat["properties"]
        lon, lat = feat["geometry"]["coordinates"]
        if bounds and not (bounds[0] <= lon <= bounds[2] and bounds[1] <= lat <= bounds[3]):
            continue
        if district and str(p.get("district", "")).lower() != district.strip().lower():
            continue
        if operator and operator.lower() not in str(p.get("operator", "")).lower():
            continue
        if min_kw is not None and (p.get("max_power_kw") is None or float(p["max_power_kw"]) < min_kw):
            continue
        if source and source.lower() not in str(p.get("sources", "")).lower():
            continue
        if float(p.get("confidence_score", 0.0) or 0.0) < min_conf:
            continue
        out.append(feat)

    paged = out[offset : offset + limit]
    return {"type": "FeatureCollection", "total": len(out), "features": paged}


@router.get("/tata-overlay")
def get_tata_overlay(state: Literal["maharashtra", "karnataka"] = "maharashtra") -> dict[str, Any]:
    return STORE.get_state(state).tata_geojson
