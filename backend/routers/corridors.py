"""National Highway corridor spacing audit endpoints (Lens C)."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException

from backend.services.data_store import STORE

router = APIRouter(prefix="/api", tags=["corridors"])


@router.get("/corridors")
def get_corridors(state: Literal["maharashtra", "karnataka"] = "maharashtra") -> dict[str, Any]:
    bundle = STORE.get_state(state)
    return {
        "state": state,
        "summary": bundle.corridor_summary,
        "geojson": bundle.corridors_geojson,
    }


@router.get("/corridors/{corridor_ref}")
def get_corridor_detail(
    corridor_ref: str,
    state: Literal["maharashtra", "karnataka"] = "maharashtra",
) -> dict[str, Any]:
    bundle = STORE.get_state(state)
    target = corridor_ref.strip().lower()
    segs = [
        f
        for f in bundle.corridors_geojson.get("features", [])
        if str(f["properties"].get("corridor_ref", "")).lower() == target
    ]
    if not segs:
        raise HTTPException(status_code=404, detail=f"Corridor '{corridor_ref}' not found in {state}")
    summary = next((s for s in bundle.corridor_summary if str(s.get("corridor_ref", "")).lower() == target), {})
    return {"state": state, "summary": summary, "geojson": {"type": "FeatureCollection", "features": segs}}
