"""FastAPI application entrypoint for EV Infra Map India."""

from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse

from backend.routers import chargers, corridors, districts, export, forecast, meta, sites
from backend.services.data_store import STORE

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_FILE = BASE_DIR / "frontend" / "index.html"
SNAPSHOT_FILE = BASE_DIR / "snapshot" / "offline_snapshot.json"
SNAPSHOT_JS_FILE = BASE_DIR / "snapshot" / "offline_snapshot.js"
DOCS_DIR = BASE_DIR / "docs"

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(name)s | %(message)s")
logger = logging.getLogger("ev_infra_api")


@asynccontextmanager
async def lifespan(app: FastAPI):
    STORE.load()
    sites.warm_sites_cache()
    logger.info(
        "Loaded artifacts: %d districts, %d chargers, %d corridor segments, %d sites, %d Tata MH public",
        len(STORE.districts_geojson.get("features", [])),
        len(STORE.chargers_geojson.get("features", [])),
        len(STORE.corridors_geojson.get("features", [])),
        len(STORE.sites_geojson.get("features", [])),
        len(STORE.tata_geojson.get("features", [])),
    )
    yield


app = FastAPI(
    title="EV Infra Map India — Planning & Decision-Support API",
    version="2.0.0",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(GZipMiddleware, minimum_size=1000)


@app.middleware("http")
async def timing_middleware(request: Request, call_next):
    t0 = time.perf_counter()
    resp = await call_next(request)
    resp.headers["X-Response-Time-Ms"] = f"{(time.perf_counter() - t0) * 1000:.1f}"
    return resp


app.include_router(meta.router)
app.include_router(districts.router)
app.include_router(chargers.router)
app.include_router(corridors.router)
app.include_router(forecast.router)
app.include_router(sites.router)
app.include_router(export.router)


@app.get("/", include_in_schema=False)
def serve_frontend() -> FileResponse:
    return FileResponse(FRONTEND_FILE)


@app.get("/offline_snapshot.json", include_in_schema=False)
def serve_snapshot() -> FileResponse:
    if SNAPSHOT_FILE.exists():
        return FileResponse(SNAPSHOT_FILE, media_type="application/json")
    return JSONResponse({"error": "snapshot not built yet"}, status_code=404)  # type: ignore[return-value]


@app.get("/offline_snapshot.js", include_in_schema=False)
def serve_snapshot_js() -> FileResponse:
    if SNAPSHOT_JS_FILE.exists():
        return FileResponse(SNAPSHOT_JS_FILE, media_type="application/javascript")
    return JSONResponse({"error": "snapshot js not built yet"}, status_code=404)  # type: ignore[return-value]


@app.get("/docs/methodology", include_in_schema=False)
def serve_methodology() -> FileResponse:
    meth = DOCS_DIR / "METHODOLOGY.md"
    if meth.exists():
        return FileResponse(meth, media_type="text/markdown")
    return FileResponse(FRONTEND_FILE)