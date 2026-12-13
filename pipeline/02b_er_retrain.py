"""
Step 02b: Retrain & Evaluate Entity-Resolution Classifier on Human Labels (P0-4).

Checks `data/interim/er_labels.csv` (or `er_labels_to_review.csv` if copied in)
for at least 100 valid `human_verified_match` (0/1) rows. If fewer than 100 exist,
exits cleanly without faking `human_verified` metrics.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import f1_score, precision_score, recall_score
from sklearn.model_selection import train_test_split

from pipeline.config import INTERIM_DIR, load_parameters, setup_logger


def retrain_from_human_labels(
    state_key: str = "maharashtra",
    min_human_rows: int = 100,
    labels_csv: Path | None = None,
    metrics_out: Path | None = None,
) -> dict[str, Any]:
    logger = setup_logger("02b_er_retrain")
    params = load_parameters()
    seed = int(params["meta"]["random_seed"])
    suffix = "" if state_key == "maharashtra" else f"_{state_key}"
    labels_path = labels_csv or (INTERIM_DIR / f"er_labels{suffix}.csv")
    review_path = INTERIM_DIR / f"er_labels_to_review{suffix}.csv"
    metrics_path = metrics_out or (INTERIM_DIR / f"er_metrics{suffix}.json")

    search_paths = [labels_path] if labels_csv is not None else [labels_path, review_path]
    frames = []
    for p in search_paths:
        if p.exists():
            df = pd.read_csv(p)
            if "human_verified_match" in df.columns:
                df = df[df["human_verified_match"].astype(str).str.strip().isin(["0", "1"])].copy()
                if not df.empty:
                    frames.append(df)

    human_df = pd.concat(frames, ignore_index=True).drop_duplicates(subset=["id_i", "id_j"]) if frames else pd.DataFrame()
    if len(human_df) < min_human_rows:
        msg = (
            f"[{state_key}] Found {len(human_df)} human-verified ER pairs (< {min_human_rows} required). "
            "Exiting cleanly; metrics remain provisional_rule_seeded."
        )
        logger.info(msg)
        print(msg)
        return {"status": "skipped_insufficient_human_labels", "human_labelled_rows": int(len(human_df))}

    feature_cols = ["dist_m", "name_token_set", "name_jaro_winkler", "op_token_set", "op_jaro_winkler", "blended_sim"]
    missing = [c for c in feature_cols if c not in human_df.columns]
    if missing:
        raise ValueError(f"Human label file missing ER feature columns: {missing}")

    X = human_df[feature_cols].fillna(0.0).to_numpy(dtype=float)
    y = human_df["human_verified_match"].astype(int).to_numpy()
    if len(set(y)) < 2:
        raise ValueError("Human labels must contain both matches (1) and non-matches (0).")

    X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.30, random_state=seed, stratify=y)
    clf = LogisticRegression(max_iter=1000, random_state=seed).fit(X_train, y_train)
    y_pred = clf.predict(X_test)

    existing = json.loads(metrics_path.read_text(encoding="utf-8")) if metrics_path.exists() else {}
    existing.update({
        "classifier": "LogisticRegression",
        "label_status": "human_verified",
        "n_total_pairs": int(len(human_df)),
        "n_train_pairs": int(len(X_train)),
        "n_test_pairs": int(len(X_test)),
        "positive_rate": round(float(y.mean()), 4),
        "precision": round(float(precision_score(y_test, y_pred, zero_division=0)), 4),
        "recall": round(float(recall_score(y_test, y_pred, zero_division=0)), 4),
        "f1": round(float(f1_score(y_test, y_pred, zero_division=0)), 4),
    })
    metrics_path.write_text(json.dumps(existing, indent=2), encoding="utf-8")
    logger.info("[%s] Retrained ER on %d human labels -> F1=%.4f (status=human_verified)", state_key, len(human_df), existing["f1"])
    return existing


def main() -> None:
    parser = argparse.ArgumentParser(description="Retrain ER classifier on human-verified labels if >= 100 rows filled.")
    parser.add_argument("--state", default="maharashtra", choices=["maharashtra", "karnataka"])
    parser.add_argument("--min-rows", type=int, default=100)
    args = parser.parse_args()
    retrain_from_human_labels(args.state, args.min_rows)


if __name__ == "__main__":
    main()
