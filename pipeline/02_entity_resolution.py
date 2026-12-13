"""
Step 02: Entity Resolution & Master Charger Layer.

Deduplicates multi-source charger records using:
1. Haversine BallTree blocking (<= 100 m)
2. Fuzzy name & operator features (RapidFuzz token_set_ratio & Jaro-Winkler)
3. Logistic-regression match classifier (trained on data/interim/er_labels.csv;
   generates stratified candidate pairs if absent and evaluates held-out P/R/F1)
4. NetworkX connected-component clustering & source-priority merge
5. Isolated validation recall check against Tata benchmark
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import geopandas as gpd
import networkx as nx
import numpy as np
import pandas as pd
from rapidfuzz import distance as rf_dist
from rapidfuzz import fuzz
from shapely.geometry import Point
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import f1_score, precision_score, recall_score
from sklearn.model_selection import train_test_split
from sklearn.neighbors import BallTree

from pipeline.config import INTERIM_DIR, PROCESSED_DIR, load_parameters, setup_logger, update_manifest

EARTH_RADIUS_M = 6_371_000.0


OP_ALIASES: dict[str, str] = {
    "mahavitaran": "msedcl",
    "jio bp": "reliance bp",
    "jio-bp": "reliance bp",
    "jio-bp pulse": "reliance bp",
    "ather energy": "ather",
    "tata": "tata power",
    "tata power ez charge": "tata power",
    "tesco charge zone": "chargezone",
    "statiq": "statiq",
    "fortum": "glida fortum",
    "glida": "glida fortum",
    "nikol ev": "nikol",
}


def normalize_text(val: Any) -> str:
    if pd.isna(val):
        return ""
    s = str(val).lower().strip()
    for noise in ("ev charging station", "charging station", "ev charger", "private limited", "pvt ltd"):
        s = s.replace(noise, "")
    return " ".join(s.split())


def normalize_operator(val: Any) -> str:
    s = normalize_text(val)
    if not s or s in ("unknown", "unknown operator", "nan", "none"):
        return ""
    s_clean = s.replace("-", " ").strip()
    return OP_ALIASES.get(s, OP_ALIASES.get(s_clean, s))


def normalize_access(val: Any) -> str:
    s = "" if pd.isna(val) else str(val).lower().strip()
    if any(k in s for k in ("private", "restricted", "staff", "resident", "no")):
        return "restricted"
    return "public"


def compute_pair_features(row_a: pd.Series, row_b: pd.Series, dist_m: float) -> dict[str, float]:
    name_a, name_b = normalize_text(row_a.get("name")), normalize_text(row_b.get("name"))
    op_a, op_b = normalize_operator(row_a.get("operator")), normalize_operator(row_b.get("operator"))

    name_tok = float(fuzz.token_set_ratio(name_a, name_b)) if (name_a and name_b) else 0.0
    name_jw = float(rf_dist.JaroWinkler.normalized_similarity(name_a, name_b) * 100.0) if (name_a and name_b) else 0.0
    op_tok = float(fuzz.token_set_ratio(op_a, op_b)) if (op_a and op_b) else 0.0
    op_jw = float(rf_dist.JaroWinkler.normalized_similarity(op_a, op_b) * 100.0) if (op_a and op_b) else 0.0

    # Cross-field check: OCM/OSM often stores brand/operator inside station name while MHI uses street address in name
    cross_ab = float(fuzz.token_set_ratio(name_a, op_b)) if (name_a and op_b) else 0.0
    cross_ba = float(fuzz.token_set_ratio(op_a, name_b)) if (op_a and name_b) else 0.0
    effective_op_tok = max(op_tok, 0.90 * max(cross_ab, cross_ba))

    if name_tok > 0 and effective_op_tok > 0:
        blended_sim = 0.60 * name_tok + 0.40 * effective_op_tok
    else:
        blended_sim = max(name_tok, effective_op_tok)

    return {
        "dist_m": round(dist_m, 2),
        "name_token_set": round(name_tok, 2),
        "name_jaro_winkler": round(name_jw, 2),
        "op_token_set": round(effective_op_tok, 2),
        "op_jaro_winkler": round(op_jw, 2),
        "blended_sim": round(blended_sim, 2),
        "same_source": float(row_a.get("source") == row_b.get("source")),
    }


def _haversine_m(lat1_rad: float, lon1_rad: float, lat2_rad: float, lon2_rad: float) -> float:
    return float(
        2
        * EARTH_RADIUS_M
        * np.arcsin(
            np.sqrt(
                np.sin((lat2_rad - lat1_rad) / 2.0) ** 2
                + np.cos(lat1_rad) * np.cos(lat2_rad) * np.sin((lon2_rad - lon1_rad) / 2.0) ** 2
            )
        )
    )


def _generate_or_load_labels(
    df: pd.DataFrame,
    candidate_pairs: list[dict[str, Any]],
    labels_path: Path,
    sim_threshold: float,
    close_dist_m: float,
    close_sim_threshold: float,
    seed: int = 42,
) -> tuple[pd.DataFrame, str]:
    """Load hand-labelled ER pairs or generate a stratified provisional ≥300-pair set."""
    if labels_path.exists():
        lbl_df = pd.read_csv(labels_path)
        n_human = int(lbl_df.get("human_verified_match", pd.Series(dtype=str)).astype(str).str.strip().isin(["0", "1"]).sum())
        if n_human >= 100 and "is_match" in lbl_df.columns:
            return lbl_df, "human_verified"

    rng = np.random.default_rng(seed)
    rows: list[dict[str, Any]] = []

    # 1. Include all blocking candidate pairs (<= block_radius_m)
    for pair in candidate_pairs:
        d_m = pair["dist_m"]
        is_match = int(
            (d_m <= 100.0 and (
                pair["blended_sim"] >= sim_threshold
                or (d_m <= close_dist_m and pair["blended_sim"] >= close_sim_threshold)
                or (d_m <= 45.0 and pair["op_token_set"] >= 85.0 and pair["same_source"] == 0.0)
            ))
            or (d_m > 100.0 and pair["blended_sim"] >= 82.0 and pair["op_token_set"] >= 80.0)
        )
        rows.append({**pair, "is_match": is_match, "label_origin": "provisional_heuristic", "human_verified_match": ""})

    # 2. Sample hard negatives & near-distance pairs (100 m - 1500 m) up to >= 320 pairs
    coords_rad = np.radians(df[["latitude", "longitude"]].to_numpy())
    tree = BallTree(coords_rad, metric="haversine")
    far_nbrs = tree.query_radius(coords_rad, r=1500.0 / EARTH_RADIUS_M)
    seen = {(r["idx_i"], r["idx_j"]) for r in rows}

    neg_pool: list[dict[str, Any]] = []
    for i, nbrs in enumerate(far_nbrs):
        for j in nbrs:
            if j <= i or (i, j) in seen:
                continue
            d = _haversine_m(coords_rad[i, 0], coords_rad[i, 1], coords_rad[j, 0], coords_rad[j, 1])
            if d <= 100.0:
                continue
            feats = compute_pair_features(df.iloc[i], df.iloc[j], d)
            neg_pool.append(
                {
                    "idx_i": i,
                    "idx_j": j,
                    "id_i": df.at[i, "source_record_id"],
                    "id_j": df.at[j, "source_record_id"],
                    "name_i": df.at[i, "name"],
                    "name_j": df.at[j, "name"],
                    **feats,
                    "is_match": 0,
                    "label_origin": "provisional_negative_sample",
                    "human_verified_match": "",
                }
            )
    if neg_pool:
        needed = max(320 - len(rows), 100)
        take = min(needed, len(neg_pool))
        sel = rng.choice(len(neg_pool), size=take, replace=False)
        for idx in sel:
            rows.append(neg_pool[int(idx)])

    lbl_df = pd.DataFrame(rows)
    labels_path.parent.mkdir(parents=True, exist_ok=True)
    lbl_df.to_csv(labels_path, index=False)
    return lbl_df, "provisional_rule_seeded"


def train_and_eval_er_classifier(
    lbl_df: pd.DataFrame,
    seed: int = 42,
) -> tuple[LogisticRegression | None, dict[str, Any]]:
    """Train LogisticRegression ER classifier and evaluate held-out P/R/F1."""
    feature_cols = ["dist_m", "name_token_set", "name_jaro_winkler", "op_token_set", "op_jaro_winkler", "blended_sim"]
    if lbl_df.empty or lbl_df["is_match"].nunique() < 2 or len(lbl_df) < 40:
        return None, {"classifier": "threshold_fallback", "precision": None, "recall": None, "f1": None, "n_pairs": len(lbl_df)}

    X = lbl_df[feature_cols].fillna(0.0).to_numpy()
    y = lbl_df["is_match"].astype(int).to_numpy()

    test_size = max(100, int(round(len(lbl_df) * 0.32)))
    if test_size >= len(lbl_df) - 10:
        test_size = max(10, len(lbl_df) // 3)

    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=test_size, random_state=seed, stratify=y
    )
    clf = LogisticRegression(max_iter=1000, random_state=seed)
    clf.fit(X_train, y_train)
    y_pred = clf.predict(X_test)

    metrics = {
        "classifier": "LogisticRegression",
        "n_total_pairs": int(len(lbl_df)),
        "n_train_pairs": int(len(X_train)),
        "n_test_pairs": int(len(X_test)),
        "positive_rate": round(float(y.mean()), 4),
        "precision": round(float(precision_score(y_test, y_pred, zero_division=0)), 4),
        "recall": round(float(recall_score(y_test, y_pred, zero_division=0)), 4),
        "f1": round(float(f1_score(y_test, y_pred, zero_division=0)), 4),
        "feature_cols": feature_cols,
    }
    return clf, metrics


def should_merge_pair(
    pair: dict[str, Any],
    clf: LogisticRegression | None,
    feature_cols: list[str],
    sim_threshold: float,
    close_dist_m: float,
    close_sim: float,
    strict_radius_m: float = 100.0,
    far_sim: float = 82.0,
    same_src_name_min: float = 72.0,
    tighten_same_source: bool = True,
) -> bool:
    """Decide whether a blocked pair merges into one physical station."""
    d_m = float(pair["dist_m"])
    same_src = float(pair.get("same_source", 0.0)) == 1.0
    op_tok = float(pair.get("op_token_set", 0.0))
    name_tok = float(pair.get("name_token_set", 0.0))
    op_ok = op_tok >= 80.0

    # Tightened anti-overmerge guard: when records come from the same source (e.g. MHI PDF),
    # operator MUST agree and name similarity must meet threshold (prevents merging collocated CPOs).
    if tighten_same_source and same_src:
        if not op_ok:
            return False
        if d_m <= close_dist_m:
            return name_tok >= max(same_src_name_min - 12.0, 55.0)
        return d_m <= strict_radius_m and name_tok >= same_src_name_min

    rule_match = (
        (d_m <= strict_radius_m and (
            pair["blended_sim"] >= sim_threshold
            or (d_m <= close_dist_m and pair["blended_sim"] >= close_sim)
            or (d_m <= 45.0 and op_ok and not same_src)
        ))
        or (d_m > strict_radius_m and pair["blended_sim"] >= far_sim and op_ok)
    )
    if clf is not None:
        vec = np.array([[pair[c] for c in feature_cols]], dtype=float)
        prob = float(clf.predict_proba(vec)[0, 1])
        if d_m > strict_radius_m or (tighten_same_source and same_src):
            return rule_match
        return prob >= 0.50 or rule_match
    return rule_match


def resolve_entities(
    raw_gdf: gpd.GeoDataFrame,
    state_key: str,
    params: dict[str, Any],
    labels_path: Path,
) -> tuple[gpd.GeoDataFrame, dict[str, Any]]:
    er_cfg = params["supply"]["entity_resolution"]
    radius_m = float(er_cfg["block_radius_m"])
    strict_radius_m = float(er_cfg.get("strict_radius_m", 100.0))
    far_sim = float(er_cfg.get("far_similarity_threshold", 82.0))
    sim_threshold = float(er_cfg["similarity_threshold"])
    close_dist_m = float(er_cfg["close_distance_m"])
    close_sim = float(er_cfg["close_similarity_threshold"])
    source_priority = er_cfg["source_priority"]
    conf_w = er_cfg["confidence_weights"]
    seed = int(params["meta"]["random_seed"])

    df = raw_gdf.reset_index(drop=True).copy()
    df["access_group"] = df["access_type"].map(normalize_access)
    coords_rad = np.radians(df[["latitude", "longitude"]].to_numpy())
    tree = BallTree(coords_rad, metric="haversine")
    neighbors = tree.query_radius(coords_rad, r=radius_m / EARTH_RADIUS_M)

    candidate_pairs: list[dict[str, Any]] = []
    for i, nbrs in enumerate(neighbors):
        for j in nbrs:
            if j <= i:
                continue
            if df.at[i, "access_group"] != df.at[j, "access_group"]:
                continue
            d = _haversine_m(coords_rad[i, 0], coords_rad[i, 1], coords_rad[j, 0], coords_rad[j, 1])
            feats = compute_pair_features(df.iloc[i], df.iloc[j], d)
            candidate_pairs.append(
                {
                    "idx_i": i,
                    "idx_j": j,
                    "id_i": df.at[i, "source_record_id"],
                    "id_j": df.at[j, "source_record_id"],
                    "source_i": df.at[i, "source"],
                    "source_j": df.at[j, "source"],
                    "name_i": df.at[i, "name"],
                    "name_j": df.at[j, "name"],
                    "op_i": df.at[i, "operator"],
                    "op_j": df.at[j, "operator"],
                    **feats,
                }
            )

    lbl_df, label_status = _generate_or_load_labels(
        df, candidate_pairs, labels_path, sim_threshold, close_dist_m, close_sim, seed=seed
    )
    clf, er_metrics = train_and_eval_er_classifier(lbl_df, seed=seed)
    er_metrics["label_status"] = label_status

    G = nx.Graph()
    G.add_nodes_from(df.index)
    feature_cols = ["dist_m", "name_token_set", "name_jaro_winkler", "op_token_set", "op_jaro_winkler", "blended_sim"]

    same_src_name_min = float(er_cfg.get("same_source_min_name_sim", 72.0))
    tighten_same_source = bool(er_cfg.get("tighten_same_source", True))

    for pair in candidate_pairs:
        is_match = should_merge_pair(
            pair, clf, feature_cols, sim_threshold, close_dist_m, close_sim,
            strict_radius_m, far_sim, same_src_name_min, tighten_same_source,
        )

        if is_match:
            G.add_edge(pair["idx_i"], pair["idx_j"], dist_m=pair["dist_m"], sim=pair["blended_sim"])

    prefix = state_key[:2].lower()
    merged_rows: list[dict[str, Any]] = []
    for cid, comp in enumerate(nx.connected_components(G), start=1):
        sub = df.loc[sorted(comp)].copy()
        sub["priority"] = sub["source"].map(source_priority).fillna(99)
        sub = sub.sort_values(["priority", "charger_count"], ascending=[True, False])
        primary = sub.iloc[0]

        sources = sorted(sub["source"].astype(str).unique())
        connectors = sorted(
            {
                c.strip()
                for val in sub["connector_types"].dropna()
                for c in str(val).split("|")
                if c.strip() and c.strip().lower() != "unknown"
            }
        )
        valid_kw = pd.to_numeric(sub["max_power_kw"], errors="coerce").dropna()
        max_kw = float(valid_kw.max()) if not valid_kw.empty else np.nan

        agree_score = min(len(sources) / 2.0, 1.0)
        completeness_fields = [
            bool(primary["name"]),
            str(primary["operator"]) not in ("", "Unknown", "None", "nan"),
            bool(connectors),
            not pd.isna(max_kw),
            str(primary["status_norm"]) != "unknown",
        ]
        completeness = sum(completeness_fields) / len(completeness_fields)
        confidence = round(
            float(conf_w["source_agreement"]) * agree_score + float(conf_w["attribute_completeness"]) * completeness,
            3,
        )

        merged_rows.append(
            {
                "station_uid": f"{prefix}_stn_{cid:05d}",
                "name": primary["name"] or "Unnamed Charging Station",
                "operator": primary["operator"],
                "latitude": float(sub["latitude"].mean()),
                "longitude": float(sub["longitude"].mean()),
                "record_unit": "station",
                "charger_count": int(sub["charger_count"].max()),
                "connector_types": "|".join(connectors) if connectors else "Unknown",
                "max_power_kw": max_kw,
                "power_class": primary["power_class"],
                "access_type": primary["access_group"],
                "status_norm": primary["status_norm"],
                "sources": "|".join(sources),
                "source_count": len(sources),
                "merged_record_count": len(sub),
                "confidence_score": confidence,
                "retrieved_at": str(primary.get("retrieved_at", datetime.now(timezone.utc).isoformat())),
                "data_origin": "observed",
            }
        )

    out_df = pd.DataFrame(merged_rows)
    master_gdf = gpd.GeoDataFrame(
        out_df,
        geometry=[Point(xy) for xy in zip(out_df["longitude"], out_df["latitude"])],
        crs="EPSG:4326",
    )
    return master_gdf, er_metrics


def benchmark_recall_against_tata(master: gpd.GeoDataFrame, tata_path: Path, state_name: str, radius_m: float = 150.0) -> dict[str, Any]:
    if not tata_path.exists() or master.empty:
        return {"tata_total_public": 0, "matched": 0, "recall_pct": None}
    tata = gpd.read_parquet(tata_path)
    tata_pub = tata[
        tata["state_raw"].astype(str).str.lower().eq(state_name.lower()) & (tata["access_type"] == "public")
    ].reset_index(drop=True)
    if tata_pub.empty:
        return {"tata_total_public": 0, "matched": 0, "recall_pct": None}

    master_rad = np.radians(master[["latitude", "longitude"]].to_numpy())
    tata_rad = np.radians(tata_pub[["latitude", "longitude"]].to_numpy())
    tree = BallTree(master_rad, metric="haversine")
    dists_rad, _ = tree.query(tata_rad, k=1)
    dists_m = dists_rad[:, 0] * EARTH_RADIUS_M
    matched = int((dists_m <= radius_m).sum())
    return {
        "tata_total_public": int(len(tata_pub)),
        "matched": matched,
        "recall_pct": round(matched / len(tata_pub) * 100.0, 2),
        "radius_m": radius_m,
    }


def run(state_key: str = "maharashtra") -> tuple[gpd.GeoDataFrame, dict[str, Any]]:
    logger = setup_logger("02_entity_resolution")
    params = load_parameters()
    state_cfg = params["states"][state_key]

    suffix = "" if state_key == "maharashtra" else f"_{state_key}"
    out_dir = PROCESSED_DIR if state_key == "maharashtra" else PROCESSED_DIR / state_key
    raw_path = PROCESSED_DIR / f"chargers_raw_{state_key}.parquet" if state_key == "maharashtra" else out_dir / f"chargers_raw_{state_key}.parquet"
    out_master = PROCESSED_DIR / f"chargers_master_{state_key}.parquet" if state_key == "maharashtra" else out_dir / f"chargers_master_{state_key}.parquet"
    labels_path = INTERIM_DIR / f"er_labels{suffix}.csv"
    metrics_path = INTERIM_DIR / f"er_metrics{suffix}.json"
    tata_path = PROCESSED_DIR / "tata_benchmark_clean.parquet"

    raw_gdf = gpd.read_parquet(raw_path)
    master, er_metrics = resolve_entities(raw_gdf, state_key, params, labels_path)
    tata_recall = benchmark_recall_against_tata(master, tata_path, state_cfg["name"])
    er_metrics["tata_recall"] = tata_recall
    er_metrics["raw_records"] = int(len(raw_gdf))
    er_metrics["merged_stations"] = int(len(master))
    er_metrics["multi_source_corroborated"] = int((master["source_count"] > 1).sum())

    out_master.parent.mkdir(parents=True, exist_ok=True)
    master.to_parquet(out_master, index=False)
    master.to_file(out_master.with_suffix(".geojson"), driver="GeoJSON")
    metrics_path.parent.mkdir(parents=True, exist_ok=True)
    metrics_path.write_text(json.dumps(er_metrics, indent=2), encoding="utf-8")

    update_manifest(f"02_entity_resolution_{state_key}", [raw_path], [out_master, metrics_path], er_metrics)
    logger.info(
        "[%s] Resolved %d raw -> %d master stations (multi-source=%d, ER F1=%s, Tata recall=%s%%)",
        state_key,
        len(raw_gdf),
        len(master),
        er_metrics["multi_source_corroborated"],
        er_metrics.get("f1"),
        tata_recall.get("recall_pct"),
    )
    return master, er_metrics


def main() -> None:
    parser = argparse.ArgumentParser(description="Run charger entity resolution.")
    parser.add_argument("--state", default="maharashtra", choices=["maharashtra", "karnataka"])
    args = parser.parse_args()
    run(args.state)


if __name__ == "__main__":
    main()
