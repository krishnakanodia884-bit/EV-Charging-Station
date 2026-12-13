"""Pydantic schemas and explicit column registry for EV Infra Map India API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

REQUIRED_DISTRICT_COLUMNS = (
    "district",
    "state",
    "total_ev",
    "pcde_total",
    "open_stations",
    "open_chargers",
    "effective_chargers",
    "lens_a_score",
    "lens_b_2022_score",
    "lens_b_2024_score",
    "lens_c_2022_score",
    "lens_c_2024_score",
    "exposure_traffic_score",
    "population_urban_score",
    "grid_readiness_gap_score",
    "gap_score_2022",
    "gap_score_2024",
    "gap_rank_2022",
    "gap_rank_2024",
    "ev_fy30_conservative",
    "ev_fy30_baseline",
    "ev_fy30_accelerated",
    "chargers_needed_fy30_conservative",
    "chargers_needed_fy30_baseline",
    "chargers_needed_fy30_accelerated",
)


class HealthResponse(BaseModel):
    status: str
    districts_loaded: int
    chargers_loaded: int
    corridor_segments_loaded: int
    mclp_sites_loaded: int
    tata_public_mh_loaded: int
    ahp_consistency_ratio: float


class MetaResponse(BaseModel):
    schema_version: str
    updated_at: str
    ahp_criteria: list[str]
    ahp_default_weights: dict[str, float]
    ahp_consistency_ratio: float
    norms: dict[str, Any]
    scenarios: dict[str, Any]
    data_origins: dict[str, str]
    manifest: dict[str, Any]


class SiteQueryParams(BaseModel):
    level: Literal["state", "district", "city", "corridor"] = "state"
    id: str | None = None
    budget: int = Field(default=35, ge=1, le=200)
    radius: float = Field(default=2.5, gt=0.2, le=50.0)
