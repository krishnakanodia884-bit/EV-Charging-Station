"""Fail if any tracked file or .env.example contains a non-placeholder OCM_API_KEY or UUID key."""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
ALLOWED_PLACEHOLDERS = {"", "your_key_here", "your-uuid-key-here", "your_ocm_api_key_from_env"}
KEY_ASSIGN_RE = re.compile(r'OCM_API_KEY\s*=\s*["\']?([A-Za-z0-9_-]{12,})["\']?')


def scan_repo() -> list[str]:
    violations: list[str] = []
    skip_dirs = {".git", "__pycache__", ".venv", "venv", "archive", "data", "snapshot", "outputs"}
    for path in ROOT_DIR.rglob("*"):
        if not path.is_file() or any(part in skip_dirs for part in path.parts):
            continue
        if path.suffix.lower() in {".png", ".jpg", ".pdf", ".parquet", ".pptx", ".xlsx", ".zip", ".webm"}:
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            m = KEY_ASSIGN_RE.search(line)
            if m:
                val = m.group(1).strip().lower()
                if val not in ALLOWED_PLACEHOLDERS and "example" not in val:
                    violations.append(f"{path.relative_to(ROOT_DIR).as_posix()}:{lineno}")
    return violations


def main() -> None:
    hits = scan_repo()
    if hits:
        print(f"ERROR: Non-placeholder OCM_API_KEY assignment found in: {hits}")
        sys.exit(1)
    print("Secret hygiene check PASSED: no non-placeholder OCM_API_KEY found.")


if __name__ == "__main__":
    main()
