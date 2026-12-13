"""FY2030 EV forecast & charger requirement estimator endpoints."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Query

from backend.services.data_store import STORE

router = APIRouter(prefix="/api", tags=["forecast"])


@router.get("/forecast")
def get_forecast(
    district: str | None = None,
    vehicle_class: str | None = Query(default=None, alias="class"),
    scenario: Literal["conservative", "baseline", "accelerated"] | None = None,
    state: Literal["maharashtra", "karnataka"] = "maharashtra",
) -> dict[str, Any]:
    df = STORE.get_state(state).forecast_df
    if df.empty:
        return {"rows": []}
    sub = df.copy()
    if district:
        sub = sub[sub["district"].str.lower() == district.strip().lower()]
    if scenario:
        sub = sub[sub["scenario"] == scenario]
    records = sub.to_dict(orient="records")
    if vehicle_class:
        cls_col = f"fy30_{vehicle_class}"
        records = [
            {
                "district": r["district"],
                "scenario": r["scenario"],
                "vehicle_class": vehicle_class,
                "fy30_stock": r.get(cls_col),
                "data_origin": r["data_origin"],
            }
            for r in records
        ]
    return {"count": len(records), "rows": records}


@router.get("/requirements")
def get_requirements(
    level: Literal["district", "city", "corridor"] = "district",
    scenario: Literal["conservative", "baseline", "accelerated"] = "baseline",
    state: Literal["maharashtra", "karnataka"] = "maharashtra",
) -> dict[str, Any]:
    bundle = STORE.get_state(state)
    if level == "corridor":
        rows = [
            {
                "corridor_ref": c["corridor_ref"],
                "corridor_name": c["corridor_name"],
                "length_km": c["length_km"],
                "gaps_gt_25km": c["gaps_gt_25km"],
                "gaps_gt_20km": c["gaps_gt_20km"],
                "min_chargers_norm_2022": max(int(round(c["length_km"] / 25.0)) - c["snapped_open_stations"], 0),
                "min_chargers_norm_2024": max(int(round(c["length_km"] / 20.0)) - c["snapped_open_stations"], 0),
                "source": c.get("source", "morth_nhai_waypoint_fallback"),
                "data_origin": c["data_origin"],
            }
            for c in bundle.corridor_summary
        ]
        return {"state": state, "level": "corridor", "scenario": scenario, "rows": rows}

    df = bundle.requirements_df
    if df.empty:
        return {"state": state, "level": level, "scenario": scenario, "rows": []}
    sub = df[df["scenario"] == scenario].copy()
    if level == "city":
        cities = STORE.params["states"][state].get("cities", [])
        if cities:
            sub = sub[sub["district"].str.contains("|".join(cities), case=False, na=False)]
    return {"state": state, "level": level, "scenario": scenario, "rows": sub.to_dict(orient="records")}
