"""
Step 00: Data Audit & Integrity Check.

Inspects every Parquet and GeoJSON artifact under data/ (raw, interim, processed)
and prints shape, columns, null rates, CRS, bbox checks (India & Maharashtra),
and duplicate ID checks. Writes docs/DATA_AUDIT.md.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import geopandas as gpd
import pandas as pd

from pipeline.config import DATA_DIR, DOCS_DIR, ROOT_DIR, load_parameters, setup_logger, update_manifest

INDIA_BBOX = (6.0, 68.0, 38.0, 98.0)  # (S, W, N, E)
ID_CANDIDATES = ("station_uid", "source_record_id", "rto_code", "district", "segment_id", "h3_cell")


def _audit_dataframe(df: pd.DataFrame, path: Path, mh_bbox: tuple[float, float, float, float]) -> dict[str, Any]:
    crs_str = str(df.crs) if isinstance(df, gpd.GeoDataFrame) else "N/A (tabular)"
    null_pct = {col: round(float(df[col].isna().mean() * 100.0), 1) for col in df.columns}
    high_nulls = {k: v for k, v in null_pct.items() if v > 0}

    dup_checks: dict[str, int] = {}
    for col in ID_CANDIDATES:
        if col in df.columns and col != "district":
            dup_checks[col] = int(df[col].duplicated().sum())
        elif col == "district" and path.name.startswith("mh_district"):
            dup_checks[col] = int(df[col].duplicated().sum())

    bbox_status = "N/A"
    if isinstance(df, gpd.GeoDataFrame) and not df.empty and "geometry" in df.columns:
        bounds = df.to_crs("EPSG:4326").total_bounds  # [minx, miny, maxx, maxy]
        in_india = (
            bounds[1] >= INDIA_BBOX[0] - 0.5
            and bounds[0] >= INDIA_BBOX[1] - 0.5
            and bounds[3] <= INDIA_BBOX[2] + 0.5
            and bounds[2] <= INDIA_BBOX[3] + 0.5
        )
        in_mh = (
            bounds[1] >= mh_bbox[0] - 0.5
            and bounds[0] >= mh_bbox[1] - 0.5
            and bounds[3] <= mh_bbox[2] + 0.5
            and bounds[2] <= mh_bbox[3] + 0.5
        )
        bbox_status = f"bounds={[round(float(x), 3) for x in bounds]}, in_india={in_india}, in_mh={in_mh}"
    elif {"latitude", "longitude"}.issubset(df.columns) and not df.empty:
        lat_min, lat_max = float(df["latitude"].min()), float(df["latitude"].max())
        lon_min, lon_max = float(df["longitude"].min()), float(df["longitude"].max())
        in_india = lat_min >= INDIA_BBOX[0] and lat_max <= INDIA_BBOX[2] and lon_min >= INDIA_BBOX[1] and lon_max <= INDIA_BBOX[3]
        in_mh = lat_min >= mh_bbox[0] and lat_max <= mh_bbox[2] and lon_min >= mh_bbox[1] and lon_max <= mh_bbox[3]
        bbox_status = f"lat=[{lat_min:.3f},{lat_max:.3f}], lon=[{lon_min:.3f},{lon_max:.3f}], in_india={in_india}, in_mh={in_mh}"

    return {
        "file": str(path.relative_to(ROOT_DIR)).replace("\\", "/"),
        "size_kb": round(path.stat().st_size / 1024.0, 1),
        "rows": int(len(df)),
        "cols": int(len(df.columns)),
        "crs": crs_str,
        "columns": [f"{c} ({df[c].dtype})" for c in df.columns],
        "non_zero_null_pct": high_nulls,
        "duplicate_ids": dup_checks,
        "bbox_check": bbox_status,
    }


def run_audit() -> Path:
    logger = setup_logger("00_audit")
    params = load_parameters()
    mh_bbox = tuple(params["states"]["maharashtra"]["bbox"])

    files = sorted(
        p
        for sub in ("raw", "interim", "processed")
        if (DATA_DIR / sub).exists()
        for p in (DATA_DIR / sub).rglob("*")
        if p.suffix.lower() in {".parquet", ".geojson"}
    )

    records: list[dict[str, Any]] = []
    for path in files:
        try:
            if path.suffix.lower() == ".parquet":
                try:
                    df: pd.DataFrame = gpd.read_parquet(path)
                except Exception:
                    df = pd.read_parquet(path)
            else:
                df = gpd.read_file(path)
            rec = _audit_dataframe(df, path, mh_bbox)  # type: ignore[arg-type]
            records.append(rec)
            logger.info("Audited %s: rows=%d cols=%d crs=%s", rec["file"], rec["rows"], rec["cols"], rec["crs"])
        except Exception as exc:
            logger.error("Failed auditing %s: %s", path, exc)
            records.append({"file": str(path), "error": str(exc)})

    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    out_md = DOCS_DIR / "DATA_AUDIT.md"
    lines = [
        "# EV Infra Map India — Data Audit Report",
        "",
        f"- **Generated at (UTC):** {datetime.now(timezone.utc).isoformat()}",
        f"- **Files audited:** {len(records)}",
        f"- **Maharashtra BBox:** `{mh_bbox}`",
        "",
        "## Summary Table",
        "",
        "| File | Size (KB) | Rows | Cols | CRS | Duplicate IDs | BBox Sanity |",
        "| --- | ---: | ---: | ---: | --- | --- | --- |",
    ]
    for r in records:
        if "error" in r:
            lines.append(f"| `{r['file']}` | - | - | - | - | - | ERROR: {r['error']} |")
        else:
            dup_str = ", ".join(f"{k}:{v}" for k, v in r["duplicate_ids"].items()) or "none"
            lines.append(
                f"| `{r['file']}` | {r['size_kb']} | {r['rows']} | {r['cols']} | `{r['crs']}` | {dup_str} | {r['bbox_check']} |"
            )

    lines.extend(["", "## Column Schemas & Null Rates", ""])
    for r in records:
        if "error" in r:
            continue
        lines.append(f"### `{r['file']}`")
        lines.append(f"- **Columns ({r['cols']}):** `{'`, `'.join(r['columns'])}`")
        lines.append(f"- **Non-zero Null %:** `{json.dumps(r['non_zero_null_pct'])}`")
        lines.append("")

    out_md.write_text("\n".join(lines), encoding="utf-8")
    update_manifest("00_audit", files, [out_md], {"files_audited": len(records)})
    logger.info("Wrote data audit report -> %s", out_md)
    return out_md


if __name__ == "__main__":
    run_audit()
