"""Shared configuration, logging, and manifest helpers for the pipeline."""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

ROOT_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT_DIR / "config" / "parameters.yaml"
DATA_DIR = ROOT_DIR / "data"
RAW_DIR = DATA_DIR / "raw"
INTERIM_DIR = DATA_DIR / "interim"
PROCESSED_DIR = DATA_DIR / "processed"
OUTPUTS_DIR = ROOT_DIR / "outputs"
DOCS_DIR = ROOT_DIR / "docs"
SNAPSHOT_DIR = ROOT_DIR / "snapshot"
LOGS_DIR = ROOT_DIR / "logs"
MANIFEST_PATH = PROCESSED_DIR / "_manifest.json"


def load_parameters(path: Path = CONFIG_PATH) -> dict[str, Any]:
    """Load and validate versioned parameters from config/parameters.yaml."""
    if not path.exists():
        raise FileNotFoundError(f"Missing parameter config file: {path}")
    with open(path, "r", encoding="utf-8") as f:
        params = yaml.safe_load(f)
    for required_key in ("meta", "states", "norms", "supply", "vehicle_classes", "ahp", "forecast", "optimiser"):
        if required_key not in params:
            raise ValueError(f"Config missing required top-level section: {required_key}")
    return params


def setup_logger(name: str) -> logging.Logger:
    """Configure console + file logger under logs/."""
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s | %(levelname)s | %(name)s | %(message)s")

    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    logger.addHandler(sh)

    fh = logging.FileHandler(LOGS_DIR / f"{name}.log", encoding="utf-8")
    fh.setFormatter(fmt)
    logger.addHandler(fh)
    return logger


def rel_path(p: Path) -> str:
    """Return workspace-relative POSIX path string for logs and manifests (avoid leaking absolute user paths)."""
    try:
        if p.is_absolute() and p.is_relative_to(ROOT_DIR):
            return p.relative_to(ROOT_DIR).as_posix()
    except Exception:
        pass
    return p.as_posix()


def sha256_file(path: Path) -> str:
    """Compute SHA-256 checksum of a file for reproducibility manifests."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def update_manifest(step_name: str, inputs: list[Path], outputs: list[Path], metrics: dict[str, Any]) -> None:
    """Record step inputs, output hashes, config version, and summary metrics in _manifest.json."""
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, Any] = {}
    if MANIFEST_PATH.exists():
        with open(MANIFEST_PATH, "r", encoding="utf-8") as f:
            manifest = json.load(f)

    manifest.setdefault("steps", {})
    manifest["updated_at"] = datetime.now(timezone.utc).isoformat()
    manifest["steps"][step_name] = {
        "ran_at": datetime.now(timezone.utc).isoformat(),
        "inputs": [str(p.relative_to(ROOT_DIR)) if p.is_absolute() and p.is_relative_to(ROOT_DIR) else str(p) for p in inputs],
        "outputs": {
            (str(p.relative_to(ROOT_DIR)) if p.is_absolute() and p.is_relative_to(ROOT_DIR) else str(p)): (
                {"exists": True, "size_bytes": p.stat().st_size, "sha256": sha256_file(p)}
                if p.exists()
                else {"exists": False}
            )
            for p in outputs
        },
        "metrics": metrics,
    }
    with open(MANIFEST_PATH, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)
