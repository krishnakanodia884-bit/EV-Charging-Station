"""Export endpoints: CSV, XLSX, GeoJSON, and PDF summary report."""

from __future__ import annotations

import io
import json
from typing import Literal

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
import pandas as pd
from fastapi import APIRouter, Query
from fastapi.responses import StreamingResponse

from backend.routers.districts import score_districts
from backend.services.data_store import STORE

router = APIRouter(prefix="/api", tags=["export"])


def _scored_df(
    w_a: float | None,
    w_b: float | None,
    w_c: float | None,
    w_exposure: float | None,
    w_pop: float | None,
    w_grid: float | None,
    norm: Literal["2022", "2024"],
    scenario: Literal["conservative", "baseline", "accelerated"],
    state: Literal["maharashtra", "karnataka"] = "maharashtra",
) -> tuple[dict, pd.DataFrame]:
    gj = score_districts(w_a, w_b, w_c, w_exposure, w_pop, w_grid, norm, scenario, state)
    rows = [f["properties"] for f in gj["features"]]
    df = pd.DataFrame(rows).sort_values("live_ahp_score", ascending=False).reset_index(drop=True)
    return gj, df


@router.get("/export/csv")
def export_csv(
    w_a: float | None = Query(default=None, ge=0, le=1),
    w_b: float | None = Query(default=None, ge=0, le=1),
    w_c: float | None = Query(default=None, ge=0, le=1),
    w_exposure: float | None = Query(default=None, ge=0, le=1),
    w_pop: float | None = Query(default=None, ge=0, le=1),
    w_grid: float | None = Query(default=None, ge=0, le=1),
    norm: Literal["2022", "2024"] = "2024",
    scenario: Literal["conservative", "baseline", "accelerated"] = "baseline",
    state: Literal["maharashtra", "karnataka"] = "maharashtra",
) -> StreamingResponse:
    _, df = _scored_df(w_a, w_b, w_c, w_exposure, w_pop, w_grid, norm, scenario, state)
    buf = io.StringIO()
    df.to_csv(buf, index=False)
    buf.seek(0)
    prefix = "mh" if state == "maharashtra" else "ka"
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={prefix}_ev_infra_scored.csv"},
    )


@router.get("/export/xlsx")
def export_xlsx(
    w_a: float | None = None,
    w_b: float | None = None,
    w_c: float | None = None,
    w_exposure: float | None = None,
    w_pop: float | None = None,
    w_grid: float | None = None,
    norm: Literal["2022", "2024"] = "2024",
    scenario: Literal["conservative", "baseline", "accelerated"] = "baseline",
    state: Literal["maharashtra", "karnataka"] = "maharashtra",
) -> StreamingResponse:
    _, df = _scored_df(w_a, w_b, w_c, w_exposure, w_pop, w_grid, norm, scenario, state)
    corr_df = pd.DataFrame(STORE.get_state(state).corridor_summary)
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="District_Scores")
        if not corr_df.empty:
            corr_df.to_excel(writer, index=False, sheet_name="Corridors")
    buf.seek(0)
    prefix = "mh" if state == "maharashtra" else "ka"
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={prefix}_ev_infra_scored.xlsx"},
    )


@router.get("/export/geojson")
def export_geojson(
    w_a: float | None = None,
    w_b: float | None = None,
    w_c: float | None = None,
    w_exposure: float | None = None,
    w_pop: float | None = None,
    w_grid: float | None = None,
    norm: Literal["2022", "2024"] = "2024",
    scenario: Literal["conservative", "baseline", "accelerated"] = "baseline",
    state: Literal["maharashtra", "karnataka"] = "maharashtra",
) -> StreamingResponse:
    gj, _ = _scored_df(w_a, w_b, w_c, w_exposure, w_pop, w_grid, norm, scenario, state)
    payload = json.dumps(gj)
    prefix = "mh" if state == "maharashtra" else "ka"
    return StreamingResponse(
        iter([payload]),
        media_type="application/geo+json",
        headers={"Content-Disposition": f"attachment; filename={prefix}_ev_infra_scored.geojson"},
    )


@router.get("/export/report.pdf")
def export_pdf(
    district: str | None = None,
    norm: Literal["2022", "2024"] = "2024",
    scenario: Literal["conservative", "baseline", "accelerated"] = "baseline",
    state: Literal["maharashtra", "karnataka"] = "maharashtra",
) -> StreamingResponse:
    _, df = _scored_df(None, None, None, None, None, None, norm, scenario, state)
    if district:
        sub = df[df["district"].str.lower() == district.strip().lower()]
        if not sub.empty:
            df = sub

    buf = io.BytesIO()
    with PdfPages(buf) as pdf:
        fig, ax = plt.subplots(figsize=(8.5, 6.0))
        ax.axis("off")
        st_title = state.title()
        title = f"EV Infra Map India — {'District Brief: ' + df.iloc[0]['district'] if district and len(df)==1 else st_title + ' Priority Brief'}"
        ax.text(0.02, 0.94, title, fontsize=14, fontweight="bold", color="#0f172a")
        ax.text(0.02, 0.89, f"Policy Norm: MoP {norm} | Scenario: {scenario.title()}", fontsize=10, color="#475569")

        top = df.head(12)
        y = 0.80
        ax.text(0.02, y, f"{'Rank':<5} {'District':<26} {'EVs':>8} {'OpenStn':>8} {'Gap':>7} {'FY30 Addl':>10}", family="monospace", fontsize=9, fontweight="bold")
        y -= 0.04
        for _, r in top.iterrows():
            line = f"{int(r['live_rank']):<5} {str(r['district'])[:25]:<26} {int(r['total_ev']):>8,} {int(r['open_stations']):>8} {float(r['live_ahp_score']):>7.1f} {int(r['fy2030_additional_chargers']):>10,}"
            ax.text(0.02, y, line, family="monospace", fontsize=8.5)
            y -= 0.045

        ax.text(0.02, 0.05, "Data Provenance: VAHAN 58 RTOs (observed), OCM+OSM+MHI PDF (observed), PCDE/Forecast/Grid (modelled/synthetic).", fontsize=8, color="#64748b")
        pdf.savefig(fig)
        plt.close(fig)

    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/pdf",
        headers={"Content-Disposition": "attachment; filename=ev_infra_report.pdf"},
    )
