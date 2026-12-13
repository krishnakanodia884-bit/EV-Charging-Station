"""
T4: Entity-Resolution Cluster Merge Audit (`tools/merge_audit.py`).

Inspects random merged multi-record clusters for Karnataka and Maharashtra, flags
clusters that merge distinct normalized operators or > 4 raw members, counts weak-text
distance-only merges, and writes `outputs/merge_audit_{state}.csv` + JSON summary.
"""

from __future__ import annotations

import argparse
import importlib
import json
from pathlib import Path
from typing import Any

import geopandas as gpd
import networkx as nx
import numpy as np
import pandas as pd

from pipeline.config import INTERIM_DIR, OUTPUTS_DIR, PROCESSED_DIR, load_parameters

_er = importlib.import_module("pipeline.02_entity_resolution")


def audit_state_merges(state_key: str, sample_n: int = 100) -> dict[str, Any]:
    params = load_parameters()
    seed = int(params["meta"]["random_seed"])
    out_dir = PROCESSED_DIR if state_key == "maharashtra" else PROCESSED_DIR / state_key
    raw_path = out_dir / f"chargers_raw_{state_key}.parquet"
    labels_path = INTERIM_DIR / (f"er_labels.csv" if state_key == "maharashtra" else f"er_labels_{state_key}.csv")

    raw_gdf = gpd.read_parquet(raw_path).reset_index(drop=True)
    # Reconstruct candidate pairs & graph decisions deterministically using 02_entity_resolution helpers
    er_cfg = params["supply"]["entity_resolution"]
    radius_m = float(er_cfg["block_radius_m"])
    strict_radius_m = float(er_cfg.get("strict_radius_m", 100.0))
    far_sim = float(er_cfg.get("far_similarity_threshold", 82.0))
    sim_threshold = float(er_cfg["similarity_threshold"])
    close_dist_m = float(er_cfg["close_distance_m"])
    close_sim = float(er_cfg["close_similarity_threshold"])
    same_src_name_min = float(er_cfg.get("same_source_min_name_sim", 72.0))
    tighten_same_source = bool(er_cfg.get("tighten_same_source", True))

    raw_gdf["access_group"] = raw_gdf["access_type"].map(_er.normalize_access)
    coords_rad = np.radians(raw_gdf[["latitude", "longitude"]].to_numpy())
    from sklearn.neighbors import BallTree

    tree = BallTree(coords_rad, metric="haversine")
    neighbors = tree.query_radius(coords_rad, r=radius_m / _er.EARTH_RADIUS_M)

    candidate_pairs: list[dict[str, Any]] = []
    for i, nbrs in enumerate(neighbors):
        for j in nbrs:
            if j <= i or raw_gdf.at[i, "access_group"] != raw_gdf.at[j, "access_group"]:
                continue
            d = _er._haversine_m(coords_rad[i, 0], coords_rad[i, 1], coords_rad[j, 0], coords_rad[j, 1])
            feats = _er.compute_pair_features(raw_gdf.iloc[i], raw_gdf.iloc[j], d)
            candidate_pairs.append({"idx_i": i, "idx_j": j, **feats})

    lbl_df = pd.read_csv(labels_path) if labels_path.exists() else pd.DataFrame()
    clf, _ = _er.train_and_eval_er_classifier(lbl_df, seed=seed) if not lbl_df.empty else (None, {})
    feature_cols = ["dist_m", "name_token_set", "name_jaro_winkler", "op_token_set", "op_jaro_winkler", "blended_sim"]

    G = nx.Graph()
    G.add_nodes_from(raw_gdf.index)
    weak_distance_merges = 0
    matched_edges = 0

    for pair in candidate_pairs:
        d_m = pair["dist_m"]
        is_match = _er.should_merge_pair(pair, clf, feature_cols, sim_threshold, close_dist_m, close_sim, strict_radius_m, far_sim, same_src_name_min, tighten_same_source)
        if is_match:
            G.add_edge(pair["idx_i"], pair["idx_j"], dist_m=d_m)
            matched_edges += 1
            if pair["name_token_set"] < 55.0 and pair["op_token_set"] < 70.0:
                weak_distance_merges += 1

    multi_clusters = [sorted(c) for c in nx.connected_components(G) if len(c) > 1]
    rng = np.random.default_rng(seed)
    take = min(sample_n, len(multi_clusters))
    chosen_idxs = rng.choice(len(multi_clusters), size=take, replace=False) if take > 0 else []

    audit_rows: list[dict[str, Any]] = []
    mixed_op_clusters = 0
    large_clusters_gt4 = 0

    for cid_num, comp in enumerate(multi_clusters, start=1):
        sub = raw_gdf.loc[comp]
        ops = sorted({_er.normalize_operator(op) for op in sub["operator"] if _er.normalize_operator(op)})
        is_mixed_op = len(ops) > 1
        is_gt4 = len(comp) > 4
        if is_mixed_op:
            mixed_op_clusters += 1
        if is_gt4:
            large_clusters_gt4 += 1

        if (cid_num - 1) in set(int(x) for x in chosen_idxs):
            for _, r in sub.iterrows():
                audit_rows.append({
                    "cluster_id": f"{state_key[:2]}_{cid_num:04d}",
                    "cluster_size": len(comp),
                    "mixed_operators_flag": is_mixed_op,
                    "gt_4_members_flag": is_gt4,
                    "distinct_ops": "|".join(ops),
                    "source": r["source"],
                    "source_record_id": r["source_record_id"],
                    "name": r["name"],
                    "operator": r["operator"],
                    "norm_operator": _er.normalize_operator(r["operator"]),
                    "latitude": round(float(r["latitude"]), 5),
                    "longitude": round(float(r["longitude"]), 5),
                    "charger_count": int(r["charger_count"]),
                })

    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    out_csv = OUTPUTS_DIR / f"merge_audit_{state_key}.csv"
    pd.DataFrame(audit_rows).to_csv(out_csv, index=False)

    summary = {
        "state": state_key,
        "raw_records": int(len(raw_gdf)),
        "master_stations": int(nx.number_connected_components(G)),
        "multi_member_clusters": int(len(multi_clusters)),
        "sampled_clusters": int(take),
        "mixed_operator_clusters": int(mixed_op_clusters),
        "clusters_gt_4_members": int(large_clusters_gt4),
        "weak_text_distance_only_edges": int(weak_distance_merges),
        "total_merged_edges": int(matched_edges),
        "audit_csv": str(out_csv.relative_to(PROCESSED_DIR.parent.parent).as_posix()),
    }
    out_json = OUTPUTS_DIR / f"merge_audit_{state_key}.json"
    out_json.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"[{state_key}] Merge Audit -> {json.dumps(summary)}")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Audit ER cluster merges for over-merging.")
    parser.add_argument("--n", type=int, default=100)
    args = parser.parse_args()
    for st in ("karnataka", "maharashtra"):
        audit_state_merges(st, sample_n=args.n)


if __name__ == "__main__":
    main()
