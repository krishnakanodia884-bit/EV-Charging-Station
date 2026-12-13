"""
Active-Learning / Uncertainty-Stratified ER Pair Sampler & HTML Reviewer (P0-4).

Selects ~250 informative / uncertain charger pairs stratified by distance band
(< 25 m, 25-100 m, 100-180 m, > 180 m) and source pair (OCM/OSM/MHI) using the
current ER logistic classifier's predicted uncertainty (|p - 0.5|), writes
`data/interim/er_labels_to_review.csv`, and generates a local HTML labelling UI
at `tools/er_reviewer.html`.
"""

from __future__ import annotations

import argparse
import html
import importlib
import json
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd

from pipeline.config import INTERIM_DIR, PROCESSED_DIR, ROOT_DIR, load_parameters
_er_mod = importlib.import_module("pipeline.02_entity_resolution")
train_and_eval_er_classifier = _er_mod.train_and_eval_er_classifier


def _distance_band(d_m: float) -> str:
    if d_m <= 25.0:
        return "0_to_25m"
    if d_m <= 100.0:
        return "25_to_100m"
    if d_m <= 180.0:
        return "100_to_180m"
    return "gt_180m"


def build_review_sample(state_key: str = "maharashtra", n_sample: int = 250) -> tuple[Path, Path]:
    params = load_parameters()
    seed = int(params["meta"]["random_seed"])
    suffix = "" if state_key == "maharashtra" else f"_{state_key}"
    out_dir = PROCESSED_DIR if state_key == "maharashtra" else PROCESSED_DIR / state_key
    raw_path = out_dir / f"chargers_raw_{state_key}.parquet"
    labels_path = INTERIM_DIR / f"er_labels{suffix}.csv"
    review_csv = INTERIM_DIR / (f"er_labels_to_review{suffix}.csv")
    html_out = ROOT_DIR / "tools" / f"er_reviewer{suffix}.html"

    raw_df = pd.DataFrame(gpd.read_parquet(raw_path).drop(columns=["geometry"], errors="ignore"))
    lbl_df = pd.read_csv(labels_path)
    clf, _ = train_and_eval_er_classifier(lbl_df, seed=seed)

    feat_cols = ["dist_m", "name_token_set", "name_jaro_winkler", "op_token_set", "op_jaro_winkler", "blended_sim"]
    X = lbl_df[feat_cols].fillna(0.0).to_numpy(dtype=float)
    probs = clf.predict_proba(X)[:, 1] if clf is not None else np.where(lbl_df["blended_sim"] >= 65.0, 0.7, 0.2)

    meta_map = raw_df.set_index("source_record_id")[["source", "operator", "latitude", "longitude", "city_raw"]].to_dict("index")
    df = lbl_df.copy()
    df["model_match_prob"] = np.round(probs, 4)
    df["uncertainty"] = np.round(1.0 - np.abs(probs - 0.5) * 2.0, 4)
    df["dist_band"] = df["dist_m"].map(_distance_band)
    df["source_i"] = df["id_i"].map(lambda k: (meta_map.get(k) or {}).get("source", ""))
    df["source_j"] = df["id_j"].map(lambda k: (meta_map.get(k) or {}).get("source", ""))
    df["op_i"] = df["id_i"].map(lambda k: (meta_map.get(k) or {}).get("operator", ""))
    df["op_j"] = df["id_j"].map(lambda k: (meta_map.get(k) or {}).get("operator", ""))
    df["lat_i"] = df["id_i"].map(lambda k: (meta_map.get(k) or {}).get("latitude", np.nan))
    df["lon_i"] = df["id_i"].map(lambda k: (meta_map.get(k) or {}).get("longitude", np.nan))
    df["lat_j"] = df["id_j"].map(lambda k: (meta_map.get(k) or {}).get("latitude", np.nan))
    df["lon_j"] = df["id_j"].map(lambda k: (meta_map.get(k) or {}).get("longitude", np.nan))
    df["source_pair"] = df.apply(lambda r: "|".join(sorted([str(r["source_i"]), str(r["source_j"])])), axis=1)
    df["stratum"] = df["dist_band"] + "__" + df["source_pair"]

    # Prioritize cross-source & uncertain pairs proportionally across strata
    df["priority_score"] = df["uncertainty"] + np.where(df["source_i"] != df["source_j"], 0.35, 0.0)
    rng = np.random.default_rng(seed)
    sampled_parts = []
    strata = df.groupby("stratum", sort=True)
    per_stratum = max(int(np.ceil(n_sample / max(len(strata), 1))), 2)
    for _, grp in strata:
        top_g = grp.sort_values("priority_score", ascending=False).head(per_stratum)
        sampled_parts.append(top_g)
    sampled = pd.concat(sampled_parts, ignore_index=True).drop_duplicates(subset=["id_i", "id_j"])
    if len(sampled) > n_sample:
        sampled = sampled.sort_values("priority_score", ascending=False).head(n_sample)
    elif len(sampled) < min(n_sample, len(df)):
        rem = df[~df.set_index(["id_i", "id_j"]).index.isin(sampled.set_index(["id_i", "id_j"]).index)]
        take = rem.sample(min(n_sample - len(sampled), len(rem)), random_state=int(rng.integers(0, 10000)))
        sampled = pd.concat([sampled, take], ignore_index=True)

    cols = [
        "id_i", "id_j", "source_i", "source_j", "name_i", "name_j", "op_i", "op_j",
        "lat_i", "lon_i", "lat_j", "lon_j", "dist_m",
        "name_token_set", "name_jaro_winkler", "op_token_set", "op_jaro_winkler",
        "blended_sim", "is_match", "label_origin", "model_match_prob",
        "uncertainty", "stratum", "human_verified_match",
    ]
    out_df = sampled[cols].copy().reset_index(drop=True)
    out_df["human_verified_match"] = ""
    out_df["human_notes"] = ""
    review_csv.parent.mkdir(parents=True, exist_ok=True)
    out_df.to_csv(review_csv, index=False)

    payload_json = json.dumps(out_df.fillna("").to_dict(orient="records")).replace("</", "<\\/")
    html_doc = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8"><title>EV Infra ER Pair Reviewer ({html.escape(state_key)})</title>
<style>
  body {{ font-family: system-ui, sans-serif; background: #0b1220; color: #e2e8f0; margin: 20px; }}
  .bar {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 14px; gap: 12px; flex-wrap: wrap; }}
  .card {{ background: #111c33; border: 1px solid #233252; border-radius: 12px; padding: 14px; margin-bottom: 10px; }}
  .grid {{ display: grid; grid-template-columns: 1fr 1fr 220px; gap: 12px; align-items: center; }}
  button {{ border: 1px solid #334155; background: #1e293b; color: #f8fafc; padding: 7px 12px; border-radius: 8px; cursor: pointer; font-weight: 600; }}
  button.yes.active {{ background: #16a34a; border-color: #22c55e; }}
  button.no.active {{ background: #dc2626; border-color: #ef4444; }}
  .meta {{ font-size: 12px; color: #94a3b8; }}
</style>
</head>
<body>
<div class="bar">
  <div><h2>EV Charger ER Reviewer — {html.escape(state_key.title())} ({len(out_df)} uncertain pairs)</h2><div class="meta">Save CSV straight into data/interim/er_labels{html.escape(suffix)}.csv, then run: python -m pipeline.02b_er_retrain --state {html.escape(state_key)}</div></div>
  <div><span id="prog">0 / {len(out_df)} labelled</span> <button onclick="exportCsv()">⬇ Export er_labels{html.escape(suffix)}.csv</button></div>
</div>
<div id="list"></div>
<script>
const ROWS = {payload_json};
function render() {{
  document.getElementById("prog").textContent = `${{ROWS.filter(r => r.human_verified_match === "0" || r.human_verified_match === "1").length}} / ${{ROWS.length}} labelled`;
  document.getElementById("list").innerHTML = ROWS.map((r, i) => `
    <div class="card">
      <div class="meta">#${{i+1}} · ${{r.stratum}} · dist=${{r.dist_m}}m · sim=${{r.blended_sim}} · P(match)=${{r.model_match_prob}}</div>
      <div class="grid">
        <div><b>${{r.source_i}}</b>: ${{r.name_i || "(unnamed)"}}<div class="meta">Op: ${{r.op_i}} (${{r.lat_i}}, ${{r.lon_i}})</div></div>
        <div><b>${{r.source_j}}</b>: ${{r.name_j || "(unnamed)"}}<div class="meta">Op: ${{r.op_j}} (${{r.lat_j}}, ${{r.lon_j}})</div></div>
        <div>
          <button class="yes ${{r.human_verified_match === "1" ? "active" : ""}}" onclick="setLbl(${{i}},'1')">Match (1)</button>
          <button class="no ${{r.human_verified_match === "0" ? "active" : ""}}" onclick="setLbl(${{i}},'0')">Not Match (0)</button>
        </div>
      </div>
    </div>`).join("");
}}
window.setLbl = (i, v) => {{ ROWS[i].human_verified_match = v; render(); }};
window.exportCsv = () => {{
  const keys = Object.keys(ROWS[0] || {{}});
  const outRows = ROWS.map(r => {{
    const row = Object.assign({{}}, r);
    if (row.human_verified_match === "0" || row.human_verified_match === "1") {{
      row.is_match = Number(row.human_verified_match);
      row.label_origin = "human";
    }}
    return row;
  }});
  const csv = [keys.join(","), ...outRows.map(r => keys.map(k => JSON.stringify(r[k] ?? "")).join(","))].join("\\n");
  const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([csv], {{type:"text/csv"}}));
  a.download = "er_labels{html.escape(suffix)}.csv"; a.click();
}};
render();
</script>
</body>
</html>"""
    html_out.parent.mkdir(parents=True, exist_ok=True)
    html_out.write_text(html_doc, encoding="utf-8")
    return review_csv, html_out


def main() -> None:
    parser = argparse.ArgumentParser(description="Sample ~250 uncertain ER pairs and generate local HTML reviewer.")
    parser.add_argument("--state", default="maharashtra", choices=["maharashtra", "karnataka"])
    parser.add_argument("--n", type=int, default=250)
    args = parser.parse_args()
    csv_p, html_p = build_review_sample(args.state, args.n)
    print(f"Wrote review sample -> {csv_p} and reviewer HTML -> {html_p}")


if __name__ == "__main__":
    main()
