"""District scoring (live AHP re-weighting), detail view, and H3 coverage endpoints."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query

from backend.services.data_store import STORE

router = APIRouter(prefix="/api", tags=["districts"])


def score_districts(
    w_a: float | None = None,
    w_b: float | None = None,
    w_c: float | None = None,
    w_exposure: float | None = None,
    w_pop: float | None = None,
    w_grid: float | None = None,
    norm: Literal["2022", "2024"] = "2024",
    scenario: Literal["conservative", "baseline", "accelerated"] = "baseline",
    state: Literal["maharashtra", "karnataka"] = "maharashtra",
) -> dict[str, Any]:
    bundle = STORE.get_state(state)
    raw = bundle.districts_geojson
    features = raw.get("features", [])
    if not features:
        return {"type": "FeatureCollection", "features": []}

    defaults = STORE.ahp_weights
    weights = [
        w_a if w_a is not None else defaults.get("lens_a_supply_demand", 0.35),
        w_b if w_b is not None else defaults.get("lens_b_urban_norm", 0.20),
        w_c if w_c is not None else defaults.get("lens_c_corridor_norm", 0.19),
        w_exposure if w_exposure is not None else defaults.get("exposure_traffic", 0.10),
        w_pop if w_pop is not None else defaults.get("population_urbanisation", 0.10),
        w_grid if w_grid is not None else defaults.get("grid_readiness", 0.06),
    ]
    w_sum = max(sum(weights), 1e-6)
    wn = [x / w_sum for x in weights]

    lens_b_col = "lens_b_2024_score" if norm == "2024" else "lens_b_2022_score"
    lens_c_col = "lens_c_2024_score" if norm == "2024" else "lens_c_2022_score"
    comp_col = "compliance_2024_pct" if norm == "2024" else "compliance_2022_pct"
    ev_col = f"ev_fy30_{scenario}"
    req_col = f"chargers_needed_fy30_2024_{scenario}" if (norm == "2024" and f"chargers_needed_fy30_2024_{scenario}" in features[0]["properties"]) else f"chargers_needed_fy30_{scenario}"

    scored: list[dict[str, Any]] = []
    for feat in features:
        p = dict(feat["properties"])
        vals = [
            float(p["lens_a_score"]),
            float(p[lens_b_col]),
            float(p[lens_c_col]),
            float(p["exposure_traffic_score"]),
            float(p["population_urban_score"]),
            float(p["grid_readiness_gap_score"]),
        ]
        live_score = round(sum(w * v for w, v in zip(wn, vals)), 2)
        p.update({
            "live_ahp_score": live_score,
            "active_norm": f"MoP {norm} ({'1x1 km / 20 km NH' if norm == '2024' else '3x3 km / 25 km NH'})",
            "active_compliance_pct": float(p.get(comp_col, 0.0) or 0.0),
            "active_scenario": scenario.title(),
            "fy2030_projected_evs": int(p.get(ev_col, 0) or 0),
            "fy2030_additional_chargers": int(p.get(req_col, 0) or 0),
            "fy2030_req_p10": int(p.get(f"chargers_needed_fy30_p10_{scenario}", p.get(req_col, 0)) or 0),
            "fy2030_req_p90": int(p.get(f"chargers_needed_fy30_p90_{scenario}", p.get(req_col, 0)) or 0),
        })
        scored.append({"type": "Feature", "geometry": feat["geometry"], "properties": p})

    # Assign live rank and rank delta vs default 2024 AHP rank
    order = sorted(range(len(scored)), key=lambda i: scored[i]["properties"]["live_ahp_score"], reverse=True)
    for rank_idx, feat_idx in enumerate(order, start=1):
        props = scored[feat_idx]["properties"]
        props["live_rank"] = rank_idx
        default_rank = int(props.get("gap_rank_2024", rank_idx))
        props["rank_delta_vs_default"] = default_rank - rank_idx

    return {"type": "FeatureCollection", "features": scored}


@router.get("/districts")
def get_districts(
    w_a: float | None = Query(default=None, ge=0, le=1),
    w_b: float | None = Query(default=None, ge=0, le=1),
    w_c: float | None = Query(default=None, ge=0, le=1),
    w_exposure: float | None = Query(default=None, ge=0, le=1),
    w_pop: float | None = Query(default=None, ge=0, le=1),
    w_grid: float | None = Query(default=None, ge=0, le=1),
    norm: Literal["2022", "2024"] = "2024",
    scenario: Literal["conservative", "baseline", "accelerated"] = "baseline",
    state: Literal["maharashtra", "karnataka"] = "maharashtra",
) -> dict[str, Any]:
    return score_districts(w_a, w_b, w_c, w_exposure, w_pop, w_grid, norm, scenario, state)


@router.get("/districts/{district_id}")
def get_district_detail(
    district_id: str,
    state: Literal["maharashtra", "karnataka"] = "maharashtra",
) -> dict[str, Any]:
    bundle = STORE.get_state(state)
    target = district_id.strip().lower()
    for feat in bundle.districts_geojson.get("features", []):
        p = feat["properties"]
        if str(p.get("district", "")).lower() == target:
            fc = (
                bundle.forecast_df[bundle.forecast_df["district"].str.lower() == target].to_dict(orient="records")
                if not bundle.forecast_df.empty
                else []
            )
            req = (
                bundle.requirements_df[bundle.requirements_df["district"].str.lower() == target].to_dict(orient="records")
                if not bundle.requirements_df.empty
                else []
            )
            return {"state": state, "district": p["district"], "properties": p, "forecast": fc, "requirements": req}
    raise HTTPException(status_code=404, detail=f"District '{district_id}' not found in {state}")


@router.get("/h3")
def get_h3_coverage(
    district: str | None = None,
    norm: Literal["2022", "2024"] = "2024",
    state: Literal["maharashtra", "karnataka"] = "maharashtra",
) -> dict[str, Any]:
    features = STORE.get_state(state).h3_geojson.get("features", [])
    cov_field = "covered_2024_1km" if norm == "2024" else "covered_2022_3km"
    filtered = []
    for feat in features:
        p = dict(feat["properties"])
        if district and str(p.get("district", "")).lower() != district.strip().lower():
            continue
        p["is_covered"] = bool(p.get(cov_field, False))
        filtered.append({"type": "Feature", "geometry": feat["geometry"], "properties": p})
    return {"type": "FeatureCollection", "features": filtered}
