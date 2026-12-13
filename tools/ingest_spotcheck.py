"""
Spot-Check Verification Ingest Tool (P0-5).

Reads `data/interim/spotcheck.csv` and checks `human_verified_on_cpo_or_gmaps` /
`human_verified_operational`. When empty, reports "0 of N verified" and makes no changes.
When filled rows exist, computes presence precision, operational rate, and city
breakdown and updates `docs/VALIDATION.md`.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

from pipeline.config import DOCS_DIR, INTERIM_DIR

TRUTHY = {"1", "true", "yes", "y", "present", "operational", "ok"}
FALSY = {"0", "false", "no", "n", "missing", "closed", "non_operational", "down"}


def _parse_bool(val: object) -> bool | None:
    s = str(val or "").strip().lower()
    if s in TRUTHY:
        return True
    if s in FALSY:
        return False
    return None


def ingest_spotcheck(spot_csv: Path = INTERIM_DIR / "spotcheck.csv", validation_md: Path = DOCS_DIR / "VALIDATION.md") -> dict[str, object]:
    if not spot_csv.exists():
        msg = f"Missing {spot_csv}. Run python -m pipeline.10_validation first."
        print(msg)
        return {"verified": 0, "total": 0}

    df = pd.read_csv(spot_csv)
    total = int(len(df))
    pres = df["human_verified_on_cpo_or_gmaps"].map(_parse_bool) if "human_verified_on_cpo_or_gmaps" in df.columns else pd.Series([None] * total)
    oper = df["human_verified_operational"].map(_parse_bool) if "human_verified_operational" in df.columns else pd.Series([None] * total)

    valid_pres = pres.dropna()
    valid_oper = oper.dropna()
    n_verified = int(len(valid_pres))

    if n_verified == 0:
        print(f"0 of {total} verified")
        return {"verified": 0, "total": total}

    presence_precision = round(float(valid_pres.mean() * 100.0), 1)
    operational_rate = round(float(valid_oper.mean() * 100.0), 1) if not valid_oper.empty else None

    df = df.copy()
    df["_present"] = pres
    df["_oper"] = oper
    ver_df = df[df["_present"].notna()]
    city_lines = []
    for city, grp in ver_df.groupby("district"):
        c_pres = round(float(grp["_present"].mean() * 100.0), 1)
        c_op = round(float(grp["_oper"].dropna().mean() * 100.0), 1) if grp["_oper"].dropna().any() or (grp["_oper"].dropna() == False).any() else "N/A"
        city_lines.append(f"| {city} | {len(grp)} | {c_pres}% | {c_op}% |" if c_op != "N/A" else f"| {city} | {len(grp)} | {c_pres}% | N/A |")

    section_lines = [
        "",
        "## 4b. Human Spot-Check Verification Results",
        "",
        f"- **Verified Stations:** {n_verified} of {total}",
        f"- **Presence Precision (verified on CPO app / Maps):** `{presence_precision}%`",
        f"- **Operational Rate (verified working):** `{operational_rate}%`" if operational_rate is not None else "- **Operational Rate:** N/A",
        "",
        "| District / City | Checked | Presence Precision | Operational Rate |",
        "| --- | ---: | ---: | ---: |",
        *city_lines,
    ]

    if validation_md.exists():
        txt = validation_md.read_text(encoding="utf-8")
        marker = "\n## 4b. Human Spot-Check Verification Results"
        if marker in txt:
            txt = txt.split(marker)[0]
        validation_md.write_text(txt.rstrip() + "\n" + "\n".join(section_lines) + "\n", encoding="utf-8")

    print(f"{n_verified} of {total} verified | presence_precision={presence_precision}% | operational_rate={operational_rate}%")
    return {"verified": n_verified, "total": total, "presence_precision_pct": presence_precision, "operational_rate_pct": operational_rate}


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingest human-verified spotcheck.csv metrics into VALIDATION.md.")
    parser.add_argument("--csv", type=Path, default=INTERIM_DIR / "spotcheck.csv")
    args = parser.parse_args()
    ingest_spotcheck(args.csv)


if __name__ == "__main__":
    main()
