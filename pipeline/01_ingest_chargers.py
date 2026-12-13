"""
Step 01: Multi-Source Public Charger Ingestion (OCM + OSM + Official MHI PDF).

Pulls Open Charge Map (via OCM_API_KEY env var) and OpenStreetMap Overpass when
network/live mode is enabled, parses official government MHI/BEE station records
from EV_OOP_Project/EV_PCS_Data_29277.pdf (cached to data/interim/), and merges
them into a standard GeoParquet schema with unit, power_class, status, and
retrieved_at preserved.
"""

from __future__ import annotations

import argparse
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import geopandas as gpd
import pandas as pd
import pdfplumber
import requests
from shapely.geometry import Point

from pipeline.config import INTERIM_DIR, OUTPUTS_DIR, PROCESSED_DIR, RAW_DIR, ROOT_DIR, load_parameters, setup_logger, update_manifest

STATE_PDF_RANGES: dict[str, tuple[int, int]] = {
    "karnataka": (300, 605),
    "maharashtra": (660, 835),
}


def classify_power(power_kw: float | None) -> str:
    if power_kw is None or pd.isna(power_kw):
        return "unknown"
    if power_kw <= 7.4:
        return "slow_ac"
    if power_kw <= 22.0:
        return "moderate_ac"
    if power_kw <= 60.0:
        return "fast_dc"
    return "ultra_fast_dc"


def fetch_ocm(bbox: tuple[float, float, float, float], logger) -> list[dict[str, Any]]:
    api_key = os.getenv("OCM_API_KEY", "").strip()
    if not api_key:
        logger.info("OCM_API_KEY not set; skipping live OCM pull.")
        return []
    south, west, north, east = bbox
    resp = requests.get(
        "https://api.openchargemap.io/v3/poi/",
        params={"output": "json", "countrycode": "IN", "maxresults": 10000, "compact": "false", "verbose": "false"},
        headers={"X-API-Key": api_key, "User-Agent": "EVInfraMapIndia/1.0", "Accept": "application/json"},
        timeout=60,
    )
    resp.raise_for_status()
    retrieved_at = datetime.now(timezone.utc).isoformat()
    rows: list[dict[str, Any]] = []
    for poi in resp.json():
        addr = poi.get("AddressInfo") or {}
        lat, lon = addr.get("Latitude"), addr.get("Longitude")
        if lat is None or lon is None:
            continue
        lat, lon = float(lat), float(lon)
        if not (south <= lat <= north and west <= lon <= east):
            continue
        conns = poi.get("Connections") or []
        powers = [c.get("PowerKW") for c in conns if c.get("PowerKW") is not None]
        max_kw = max(powers) if powers else None
        connector_types = sorted({(c.get("ConnectionType") or {}).get("Title", "Unknown") for c in conns})
        num_points = poi.get("NumberOfPoints") or sum(c.get("Quantity") or 1 for c in conns) or 1
        status = poi.get("StatusType") or {}
        is_op = status.get("IsOperational")
        rows.append(
            {
                "source_record_id": f"ocm_{poi.get('ID')}",
                "source": "open_charge_map",
                "record_unit": "station",
                "charger_count": int(num_points),
                "name": (addr.get("Title") or "").strip(),
                "operator": ((poi.get("OperatorInfo") or {}).get("Title") or "Unknown").strip(),
                "latitude": lat,
                "longitude": lon,
                "state_raw": addr.get("StateOrProvince"),
                "city_raw": addr.get("Town"),
                "connector_types": "|".join(connector_types) if connector_types else "Unknown",
                "max_power_kw": float(max_kw) if max_kw is not None else float("nan"),
                "power_class": classify_power(max_kw),
                "access_type": (poi.get("UsageType") or {}).get("Title", "public"),
                "status_raw": status.get("Title", "Unknown"),
                "status_norm": "operational" if is_op is True else ("non_operational" if is_op is False else "unknown"),
                "source_last_updated": poi.get("DateLastStatusUpdate"),
                "retrieved_at": retrieved_at,
                "data_origin": "observed",
            }
        )
    return rows


def fetch_osm(bbox: tuple[float, float, float, float], logger) -> list[dict[str, Any]]:
    south, west, north, east = bbox
    query = f'[out:json][timeout:60];nwr["amenity"="charging_station"]({south},{west},{north},{east});out center tags;'
    endpoints = [
        "https://overpass-api.de/api/interpreter",
        "https://overpass.private.coffee/api/interpreter",
    ]
    data = None
    for url in endpoints:
        try:
            resp = requests.post(url, data={"data": query}, headers={"User-Agent": "EVInfraMapIndia/1.0"}, timeout=60)
            resp.raise_for_status()
            data = resp.json()
            break
        except Exception as exc:
            logger.warning("Overpass %s failed: %s", url, exc)
            time.sleep(1)
    if data is None:
        return []

    retrieved_at = datetime.now(timezone.utc).isoformat()
    rows: list[dict[str, Any]] = []
    for el in data.get("elements", []):
        tags = el.get("tags") or {}
        lat = el.get("lat") or (el.get("center") or {}).get("lat")
        lon = el.get("lon") or (el.get("center") or {}).get("lon")
        if lat is None or lon is None:
            continue
        cap = tags.get("capacity")
        sockets = sorted(
            k.replace("socket:", "")
            for k, v in tags.items()
            if k.startswith("socket:") and not k.endswith(":output") and v not in ("no", "0")
        )
        kw_vals = []
        for k, v in tags.items():
            if k.endswith(":output") or k == "output":
                try:
                    kw_vals.append(float(str(v).lower().replace("kw", "").strip()))
                except ValueError:
                    pass
        max_kw = max(kw_vals) if kw_vals else None
        rows.append(
            {
                "source_record_id": f"osm_{el['type']}_{el['id']}",
                "source": "openstreetmap",
                "record_unit": "station",
                "charger_count": min(int(cap), 12) if (cap and str(cap).isdigit()) else 1,
                "name": (tags.get("name") or tags.get("brand") or "").strip(),
                "operator": (tags.get("operator") or tags.get("brand") or "Unknown").strip(),
                "latitude": float(lat),
                "longitude": float(lon),
                "state_raw": tags.get("addr:state"),
                "city_raw": tags.get("addr:city"),
                "connector_types": "|".join(sockets) if sockets else "Unknown",
                "max_power_kw": float(max_kw) if max_kw is not None else float("nan"),
                "power_class": classify_power(max_kw),
                "access_type": tags.get("access", "public"),
                "status_raw": tags.get("operational_status", "unknown"),
                "status_norm": "non_operational" if tags.get("operational_status") == "closed" else "operational",
                "source_last_updated": None,
                "retrieved_at": retrieved_at,
                "data_origin": "observed",
            }
        )
    return rows


def parse_mhi_pdf_for_state(state_key: str, state_name: str, logger) -> pd.DataFrame:
    """Parse official MHI/BEE 29,277-PCS PDF rows for a given state and cache to data/interim/."""
    cache_path = INTERIM_DIR / f"mhi_pcs_{state_key}.parquet"
    if cache_path.exists():
        logger.info("[%s] Reusing cached MHI PDF extract -> %s", state_key, cache_path)
        return pd.read_parquet(cache_path)

    pdf_candidates = [
        ROOT_DIR / "data" / "raw" / "EV_PCS_Data_29277.pdf",
        ROOT_DIR / "archive" / "EV_OOP_Project" / "EV_PCS_Data_29277.pdf",
        ROOT_DIR / "EV_OOP_Project" / "EV_PCS_Data_29277.pdf",
    ]
    pdf_path = next((p for p in pdf_candidates if p.exists()), pdf_candidates[0])
    if not pdf_path.exists():
        logger.warning("Official MHI PDF not found at %s; skipping.", pdf_path)
        return pd.DataFrame()

    start_p, end_p = STATE_PDF_RANGES.get(state_key, (0, 1159))
    logger.info("[%s] Parsing MHI PDF pages %d..%d (one-time extract)...", state_key, start_p, end_p)
    retrieved_at = datetime.now(timezone.utc).isoformat()
    raw_rows: list[dict[str, Any]] = []

    with pdfplumber.open(pdf_path) as pdf:
        for pno in range(start_p, min(end_p, len(pdf.pages))):
            page = pdf.pages[pno]
            txt = page.extract_text() or ""
            if state_name.lower() not in txt.lower():
                continue
            for tbl in page.extract_tables() or []:
                for row in tbl:
                    if not row or len(row) < 12:
                        continue
                    cpo, ownership, st, dist, city, loc, lat_s, lon_s, conn, chg_kw_s, _, n_conn_s = [
                        (c or "").replace("\n", " ").strip() for c in row[:12]
                    ]
                    if st.lower() != state_name.lower():
                        continue
                    try:
                        lat = float(lat_s)
                        lon = float(lon_s)
                    except ValueError:
                        continue
                    if not (6.0 <= lat <= 38.0 and 68.0 <= lon <= 98.0):
                        continue
                    try:
                        power_kw = float(chg_kw_s)
                    except ValueError:
                        power_kw = float("nan")
                    try:
                        n_conn = max(int(float(n_conn_s)), 1)
                    except ValueError:
                        n_conn = 1
                    raw_rows.append(
                        {
                            "cpo": cpo or "Unknown",
                            "ownership": ownership,
                            "state_raw": st,
                            "district_raw": dist,
                            "city_raw": city,
                            "location": loc,
                            "latitude": lat,
                            "longitude": lon,
                            "connector_type": conn or "Unknown",
                            "power_kw": power_kw,
                            "connector_count": n_conn,
                        }
                    )

    if not raw_rows:
        return pd.DataFrame()

    raw_df = pd.DataFrame(raw_rows)
    # Collapse connector-level lines at the same CPO + coordinate into station records
    grouped = (
        raw_df.groupby(["cpo", "state_raw", "district_raw", "city_raw", "location", "latitude", "longitude"], as_index=False)
        .agg(
            connector_types=("connector_type", lambda s: "|".join(sorted(set(s)))),
            max_power_kw=("power_kw", "max"),
            charger_count=("connector_count", "sum"),
            connector_lines=("connector_type", "count"),
        )
        .reset_index(drop=True)
    )
    grouped["source_record_id"] = [f"mhi_{state_key[:2]}_{i+1:05d}" for i in range(len(grouped))]
    grouped["source"] = "mhi_official_pdf"
    grouped["record_unit"] = "station"
    grouped["name"] = grouped["location"].where(grouped["location"].str.len() > 2, grouped["cpo"] + " Station")
    grouped["operator"] = grouped["cpo"]
    grouped["power_class"] = grouped["max_power_kw"].map(classify_power)
    grouped["access_type"] = "public"
    grouped["status_raw"] = "installed_govt_list"
    grouped["status_norm"] = "operational"
    grouped["source_last_updated"] = "2025-12-01"
    grouped["retrieved_at"] = retrieved_at
    grouped["data_origin"] = "observed"

    cols = [
        "source_record_id", "source", "record_unit", "charger_count", "name", "operator",
        "latitude", "longitude", "state_raw", "city_raw", "connector_types", "max_power_kw",
        "power_class", "access_type", "status_raw", "status_norm", "source_last_updated",
        "retrieved_at", "data_origin", "district_raw", "connector_lines",
    ]
    out_df = grouped[cols].copy()
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    out_df.to_parquet(cache_path, index=False)
    logger.info("[%s] Extracted %d MHI stations (%d connector rows) -> %s", state_key, len(out_df), len(raw_df), cache_path)
    return out_df


def fetch_bee_evyatra(state_key: str, state_name: str, bbox: tuple[float, float, float, float], fetch_live: bool, logger) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Ingest BEE EV Yatra public station list from local cache or API fallback."""
    local_csv = RAW_DIR / f"bee_evyatra_{state_key}.csv"
    local_json = RAW_DIR / f"bee_evyatra_{state_key}.json"
    meta = {
        "source_name": "BEE EV Yatra Portal",
        "source_key": "bee_ev_yatra",
        "url": "https://evyatra.beeindia.gov.in/",
        "unit": "station",
        "licence": "Public Govt Portal (MoP/BEE)",
        "retrieved_at": datetime.now(timezone.utc).isoformat(),
    }
    rows: list[dict[str, Any]] = []
    if local_csv.exists():
        df = pd.read_csv(local_csv)
        for i, r in df.iterrows():
            lat, lon = pd.to_numeric(r.get("latitude"), errors="coerce"), pd.to_numeric(r.get("longitude"), errors="coerce")
            if pd.isna(lat) or pd.isna(lon):
                continue
            kw = pd.to_numeric(r.get("power_kw"), errors="coerce")
            rows.append({
                "source_record_id": f"bee_{state_key[:2]}_{i+1:05d}",
                "source": "bee_ev_yatra",
                "record_unit": "station",
                "charger_count": int(pd.to_numeric(r.get("charger_count", 1), errors="coerce") or 1),
                "name": str(r.get("name", "BEE EV Yatra Station")).strip(),
                "operator": str(r.get("operator", "BEE/CPO")).strip(),
                "latitude": float(lat),
                "longitude": float(lon),
                "state_raw": state_name,
                "city_raw": str(r.get("city", "")),
                "connector_types": str(r.get("connector_types", "Unknown")),
                "max_power_kw": float(kw) if not pd.isna(kw) else float("nan"),
                "power_class": classify_power(None if pd.isna(kw) else float(kw)),
                "access_type": "public",
                "status_raw": str(r.get("status", "operational")),
                "status_norm": "operational",
                "source_last_updated": None,
                "retrieved_at": meta["retrieved_at"],
                "data_origin": "observed",
            })
        meta.update({"status": "observed_local", "count": len(rows)})
        return rows, meta

    if local_json.exists():
        raw = json.loads(local_json.read_text(encoding="utf-8"))
        for i, r in enumerate(raw if isinstance(raw, list) else raw.get("data", [])):
            lat, lon = r.get("latitude"), r.get("longitude")
            if lat is None or lon is None:
                continue
            rows.append({
                "source_record_id": f"bee_{state_key[:2]}_{i+1:05d}",
                "source": "bee_ev_yatra",
                "record_unit": "station",
                "charger_count": int(r.get("charger_count", 1) or 1),
                "name": str(r.get("name", "BEE Station")),
                "operator": str(r.get("operator", "BEE/CPO")),
                "latitude": float(lat),
                "longitude": float(lon),
                "state_raw": state_name,
                "city_raw": str(r.get("city", "")),
                "connector_types": "Unknown",
                "max_power_kw": float("nan"),
                "power_class": "unknown",
                "access_type": "public",
                "status_raw": "operational",
                "status_norm": "operational",
                "source_last_updated": None,
                "retrieved_at": meta["retrieved_at"],
                "data_origin": "observed",
            })
        meta.update({"status": "observed_local", "count": len(rows)})
        return rows, meta

    if fetch_live:
        try:
            resp = requests.get("https://evyatra.beeindia.gov.in/", timeout=10)
            resp.raise_for_status()
            meta.update({"status": "portal_no_bulk_json_endpoint_fallback_mhi", "count": 0})
        except Exception as exc:
            logger.info("[%s] BEE EV Yatra unreachable offline (%s); MHI/BEE PDF fallback used.", state_key, type(exc).__name__)
            meta.update({"status": "unavailable_offline_fallback_mhi_pdf", "count": 0})
    else:
        meta.update({"status": "unavailable_offline_fallback_mhi_pdf", "count": 0})
    return rows, meta


def fetch_datagovin_bhel_pcs(state_key: str, state_name: str, logger) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Ingest local/API data.gov.in & BHEL PCS lists if available, else log documented fallback."""
    now = datetime.now(timezone.utc).isoformat()
    dg_meta: dict[str, Any] = {
        "source_name": "data.gov.in EV PCS Open Data API",
        "source_key": "datagovin_pcs",
        "url": "https://www.data.gov.in/",
        "unit": "station",
        "licence": "NDSAP Open Govt Data",
        "retrieved_at": now,
    }
    bhel_meta: dict[str, Any] = {
        "source_name": "BHEL EV Charging Network List",
        "source_key": "bhel_pcs",
        "url": "https://www.bhel.com/",
        "unit": "station",
        "licence": "Public PSU Disclosure",
        "retrieved_at": now,
    }
    rows: list[dict[str, Any]] = []

    dg_csv = RAW_DIR / f"datagovin_ev_pcs_{state_key}.csv"
    api_key = os.getenv("DATAGOV_API_KEY", "").strip()
    if dg_csv.exists():
        df = pd.read_csv(dg_csv)
        for i, r in df.iterrows():
            lat, lon = pd.to_numeric(r.get("latitude"), errors="coerce"), pd.to_numeric(r.get("longitude"), errors="coerce")
            if pd.isna(lat) or pd.isna(lon):
                continue
            rows.append({
                "source_record_id": f"dg_{state_key[:2]}_{i+1:05d}",
                "source": "datagovin_pcs",
                "record_unit": "station",
                "charger_count": int(pd.to_numeric(r.get("charger_count", 1), errors="coerce") or 1),
                "name": str(r.get("name", "data.gov.in PCS")).strip(),
                "operator": str(r.get("operator", "Govt/PSU")).strip(),
                "latitude": float(lat),
                "longitude": float(lon),
                "state_raw": state_name,
                "city_raw": str(r.get("city", "")),
                "connector_types": str(r.get("connector_types", "Unknown")),
                "max_power_kw": float("nan"),
                "power_class": "unknown",
                "access_type": "public",
                "status_raw": "operational",
                "status_norm": "operational",
                "source_last_updated": None,
                "retrieved_at": now,
                "data_origin": "observed",
            })
        dg_meta.update({"status": "observed_local", "count": len(rows)})
    elif not api_key:
        dg_meta.update({"status": "unavailable_no_api_key_fallback_mhi", "count": 0})
    else:
        dg_meta.update({"status": "unavailable_offline_fallback_mhi", "count": 0})

    bhel_csv = RAW_DIR / f"bhel_pcs_{state_key}.csv"
    if bhel_csv.exists():
        bdf = pd.read_csv(bhel_csv)
        b_cnt = 0
        for i, r in bdf.iterrows():
            lat, lon = pd.to_numeric(r.get("latitude"), errors="coerce"), pd.to_numeric(r.get("longitude"), errors="coerce")
            if pd.isna(lat) or pd.isna(lon):
                continue
            b_cnt += 1
            rows.append({
                "source_record_id": f"bhel_{state_key[:2]}_{i+1:05d}",
                "source": "bhel_pcs",
                "record_unit": "station",
                "charger_count": int(pd.to_numeric(r.get("charger_count", 1), errors="coerce") or 1),
                "name": str(r.get("name", "BHEL EV Charger")).strip(),
                "operator": "BHEL",
                "latitude": float(lat),
                "longitude": float(lon),
                "state_raw": state_name,
                "city_raw": str(r.get("city", "")),
                "connector_types": str(r.get("connector_types", "Unknown")),
                "max_power_kw": float("nan"),
                "power_class": "unknown",
                "access_type": "public",
                "status_raw": "operational",
                "status_norm": "operational",
                "source_last_updated": None,
                "retrieved_at": now,
                "data_origin": "observed",
            })
        bhel_meta.update({"status": "observed_local", "count": b_cnt})
    else:
        bhel_meta.update({"status": "unavailable_offline_fallback_mhi_psu", "count": 0})

    logger.info("[%s] Official extra feeds: BEE=%s, data.gov.in=%s, BHEL=%s", state_key, "checked", dg_meta["status"], bhel_meta["status"])
    return rows, [dg_meta, bhel_meta]


def run(state_key: str = "maharashtra", fetch_live: bool = False, include_mhi_pdf: bool = True) -> gpd.GeoDataFrame:
    logger = setup_logger("01_ingest_chargers")
    params = load_parameters()
    state_cfg = params["states"][state_key]
    bbox = tuple(state_cfg["bbox"])
    cap_max = int(params["supply"]["winsorise_max_chargers_per_station"]["value"])

    out_dir = PROCESSED_DIR if state_key == "maharashtra" else PROCESSED_DIR / state_key
    out_dir.mkdir(parents=True, exist_ok=True)
    out_raw = out_dir / f"chargers_raw_{state_key}.parquet"

    source_audit: list[dict[str, Any]] = []
    frames: list[pd.DataFrame] = []
    if out_raw.exists():
        existing = pd.DataFrame(gpd.read_parquet(out_raw).drop(columns=["geometry"], errors="ignore"))
        ocm_osm = existing[existing["source"].isin(["open_charge_map", "openstreetmap"])].copy()
        if not ocm_osm.empty:
            frames.append(ocm_osm)
            logger.info("[%s] Loaded %d cached OCM/OSM records from %s", state_key, len(ocm_osm), out_raw)

    ocm_live_cnt = 0
    osm_live_cnt = 0
    if fetch_live:
        try:
            ocm_rows = fetch_ocm(bbox, logger)  # type: ignore[arg-type]
            ocm_live_cnt = len(ocm_rows)
            if ocm_rows:
                frames.append(pd.DataFrame(ocm_rows))
        except Exception as exc:
            logger.warning("[%s] Live OCM fetch failed (%s); preserving cached OCM if available.", state_key, type(exc).__name__)
        time.sleep(1.0)
        try:
            osm_rows = fetch_osm(bbox, logger)  # type: ignore[arg-type]
            osm_live_cnt = len(osm_rows)
            if osm_rows:
                frames.append(pd.DataFrame(osm_rows))
        except Exception as exc:
            logger.warning("[%s] Live OSM fetch failed (%s); preserving cached OSM if available.", state_key, type(exc).__name__)

    bee_rows, bee_meta = fetch_bee_evyatra(state_key, state_cfg["name"], bbox, fetch_live, logger)  # type: ignore[arg-type]
    if bee_rows:
        frames.append(pd.DataFrame(bee_rows))
    source_audit.append(bee_meta)

    extra_rows, extra_metas = fetch_datagovin_bhel_pcs(state_key, state_cfg["name"], logger)
    if extra_rows:
        frames.append(pd.DataFrame(extra_rows))
    source_audit.extend(extra_metas)

    mhi_connectors = 0
    mhi_psu_cnt = 0
    if include_mhi_pdf:
        mhi_df = parse_mhi_pdf_for_state(state_key, state_cfg["name"], logger)
        if not mhi_df.empty:
            mhi_connectors = int(mhi_df["charger_count"].sum())
            psu_mask = mhi_df["operator"].astype(str).str.contains("IOCL|BPCL|HPCL|MSEDCL|BESCOM|KSRTC|EESL|REIL|NTPC|BHEL", case=False, na=False)
            mhi_psu_cnt = int(psu_mask.sum())
            frames.append(mhi_df.drop(columns=["district_raw", "connector_lines"], errors="ignore"))

    if not frames:
        raise RuntimeError(f"No charger records obtained for {state_key} (neither cache, live API, nor MHI PDF).")

    combined = pd.concat(frames, ignore_index=True).drop_duplicates(subset=["source_record_id"])
    combined = combined[combined["latitude"].between(bbox[0] - 0.5, bbox[2] + 0.5) & combined["longitude"].between(bbox[1] - 0.5, bbox[3] + 0.5)].copy()
    combined["charger_count_raw"] = pd.to_numeric(combined["charger_count"], errors="coerce").fillna(1).astype(int)
    combined["charger_count"] = combined["charger_count_raw"].clip(upper=cap_max)
    combined["max_power_kw"] = pd.to_numeric(combined["max_power_kw"], errors="coerce")

    src_counts = combined["source"].value_counts().to_dict()
    now_iso = datetime.now(timezone.utc).isoformat()
    source_audit = [
        {"source_name": "Open Charge Map (OCM v3)", "source_key": "open_charge_map", "url": "https://api.openchargemap.io/v3/poi/", "unit": "station", "licence": "CC BY 4.0", "count": int(src_counts.get("open_charge_map", 0)), "status": "observed_cached_or_live" if src_counts.get("open_charge_map", 0) > 0 else ("unavailable_no_ocm_key_or_offline" if fetch_live else "not_fetched"), "retrieved_at": now_iso},
        {"source_name": "OpenStreetMap Overpass", "source_key": "openstreetmap", "url": "https://overpass-api.de/api/interpreter", "unit": "station", "licence": "ODbL", "count": int(src_counts.get("openstreetmap", 0)), "status": "observed_cached_or_live" if src_counts.get("openstreetmap", 0) > 0 else ("unavailable_offline" if fetch_live else "not_fetched"), "retrieved_at": now_iso},
        {"source_name": "Official MHI / BEE Consolidated List (EV_PCS_Data_29277.pdf)", "source_key": "mhi_official_pdf", "url": "EV_OOP_Project/EV_PCS_Data_29277.pdf", "unit": "station / connector", "licence": "Public Govt PDF", "count": int(src_counts.get("mhi_official_pdf", 0)), "connector_count": mhi_connectors, "psu_utility_stations": mhi_psu_cnt, "status": "observed_pdf", "retrieved_at": now_iso},
        *source_audit,
    ]
    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    src_audit_path = OUTPUTS_DIR / f"ingest_sources_{state_key}.json"
    src_audit_path.write_text(json.dumps(source_audit, indent=2), encoding="utf-8")

    gdf = gpd.GeoDataFrame(
        combined,
        geometry=[Point(xy) for xy in zip(combined["longitude"], combined["latitude"])],
        crs="EPSG:4326",
    )
    gdf.to_parquet(out_raw, index=False)
    update_manifest(
        f"01_ingest_chargers_{state_key}",
        [],
        [out_raw, src_audit_path],
        {"records": int(len(gdf)), "sources": src_counts, "ocm_live": ocm_live_cnt, "osm_live": osm_live_cnt},
    )
    logger.info("[%s] Saved %d raw charger records -> %s (%s)", state_key, len(gdf), out_raw, src_counts)
    return gdf


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingest chargers from OCM, OSM, and official MHI PDF.")
    parser.add_argument("--state", default="maharashtra", choices=["maharashtra", "karnataka"])
    parser.add_argument("--fetch-live", action="store_true")
    parser.add_argument("--no-mhi-pdf", action="store_true")
    args = parser.parse_args()
    run(args.state, fetch_live=args.fetch_live, include_mhi_pdf=not args.no_mhi_pdf)


if __name__ == "__main__":
    main()
