"""MCLP Site recommendation endpoint."""

from __future__ import annotations

import importlib
import json
from typing import Any, Literal

from fastapi import APIRouter, Query

from backend.services.data_store import STORE

router = APIRouter(prefix="/api", tags=["sites"])
_SITE_CACHE: dict[tuple[str, str, str, int, float], dict[str, Any]] = {}


@router.get("/sites")
def get_sites(
    state: Literal["maharashtra", "karnataka"] = "maharashtra",
    level: Literal["state", "district", "city", "corridor"] = "state",
    id: str | None = None,
    budget: int = Query(default=35, ge=1, le=200),
    radius: float = Query(default=2.5, gt=0.2, le=50.0),
) -> dict[str, Any]:
    bundle = STORE.get_state(state)
    if level == "state" and id is None and budget == 35 and abs(radius - 2.5) < 1e-6 and bundle.sites_geojson.get("features"):
        return {"stats": {"source": "precomputed_ilp", "state": state, "selected_sites": len(bundle.sites_geojson["features"])}, "geojson": bundle.sites_geojson}

    cache_key = (state, level, (id or "").strip().lower(), budget, round(radius, 3))
    if cache_key in _SITE_CACHE:
        return _SITE_CACHE[cache_key]

    opt_mod = importlib.import_module("pipeline.09_site_optimiser")
    sites_gdf, stats = opt_mod.optimise_sites(
        state_key=state,
        level=level,
        area_id=id,
        budget=budget,
        radius_km=radius,
        include_baselines=False,
        save_outputs=False,
    )
    payload = {"stats": stats, "geojson": json.loads(sites_gdf.to_json())}
    _SITE_CACHE[cache_key] = payload
    return payload


def warm_sites_cache() -> None:
    """Pre-warm optimiser datasets and common Top 10 / 20 / All state presets."""
    opt_mod = importlib.import_module("pipeline.09_site_optimiser")
    for st in ("maharashtra", "karnataka"):
        opt_mod._load_optimiser_inputs(st)
    for b in (10, 20, 150):
        get_sites(state="maharashtra", level="state", id=None, budget=b, radius=2.5)
