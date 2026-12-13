"""Unit and gate tests for pipeline modules (unittest & pytest compatible)."""

from __future__ import annotations

import importlib
import json
import unittest

import geopandas as gpd
import pandas as pd

from pipeline.config import OUTPUTS_DIR, PROCESSED_DIR, load_parameters


class TestPipelineGates(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.params = load_parameters()

    def test_ahp_consistency_ratio_below_threshold(self) -> None:
        mod06 = importlib.import_module("pipeline.06_gap_lenses")
        weights, cr = mod06.compute_ahp_weights(
            self.params["ahp"]["pairwise_matrix"],
            float(self.params["ahp"]["max_consistency_ratio"]),
        )
        self.assertAlmostEqual(float(weights.sum()), 1.0, places=4)
        self.assertLess(cr, 0.10)

    def test_p0_1_district_class_mix_spread_and_reconciliation(self) -> None:
        pcde = pd.read_parquet(PROCESSED_DIR / "mh_district_pcde.parquet")
        self.assertEqual(len(pcde), 35)
        cls_cols = list(self.params["vehicle_classes"]["classes"].keys())
        self.assertTrue(all(c in pcde.columns for c in cls_cols))
        self.assertTrue((pcde[cls_cols].sum(axis=1) == pcde["total_ev"]).all())

        e2w_share = pcde["e2w"] / pcde["total_ev"]
        self.assertGreater(float(e2w_share.std()), 0.01)
        self.assertGreater(float(e2w_share.max() - e2w_share.min()), 0.05)

        # Anchor totals match statewide fleet shares cleanly
        state_tot = int(pcde["total_ev"].sum())
        for c, spec in self.params["vehicle_classes"]["classes"].items():
            actual_share = float(pcde[c].sum()) / state_tot
            self.assertAlmostEqual(actual_share, float(spec["fleet_share_mh"]), places=2)

    def test_p0_2_honest_forecast_backtest(self) -> None:
        bt = pd.read_csv(OUTPUTS_DIR / "forecast_backtest_maharashtra.csv")
        self.assertEqual(len(bt), 1)
        self.assertTrue(bool(bt.iloc[0]["single_series_assumption"]))
        self.assertEqual(str(bt.iloc[0]["series"]), "state_aggregate_total_ev")

        scored = gpd.read_parquet(PROCESSED_DIR / "mh_district_scored.parquet")
        self.assertNotEqual(int(scored["e3w"].sum()), int(scored["e4w_personal"].sum()))

    def test_p0_3_disaggregation_non_circular_features(self) -> None:
        mod05 = importlib.import_module("pipeline.05_ev_disaggregation")
        for st in ("maharashtra", "karnataka"):
            cv = json.loads((OUTPUTS_DIR / f"disaggregation_cv_{st}.json").read_text(encoding="utf-8"))
            feats = set(cv.get("feature_cols", []))
            self.assertTrue(len(feats) >= 3)
            self.assertEqual(len(feats & mod05.FORBIDDEN_DISAGG_FEATURES), 0)
            self.assertNotIn("rto_count", feats)
            self.assertIn("baseline_cv_mape_pct", cv)
            self.assertIn("cv_mape_pct", cv)
            self.assertTrue(bool(cv.get("exploratory_check_only", False)))

    def test_merge_audit_and_corridor_sources_present(self) -> None:
        for st in ("maharashtra", "karnataka"):
            self.assertTrue((OUTPUTS_DIR / f"merge_audit_{st}.csv").exists())
            self.assertTrue((OUTPUTS_DIR / f"merge_audit_{st}.json").exists())
        ka_corr = pd.read_parquet(PROCESSED_DIR / "karnataka" / "ka_corridor_summary.parquet")
        self.assertIn("source", ka_corr.columns)

    def test_p0_4_and_p0_5_er_retrain_and_spotcheck_clean_exit(self) -> None:
        mod02b = importlib.import_module("pipeline.02b_er_retrain")
        res_er = mod02b.retrain_from_human_labels("maharashtra", min_human_rows=100)
        self.assertEqual(res_er["status"], "skipped_insufficient_human_labels")

        mod_sc = importlib.import_module("tools.ingest_spotcheck")
        res_sc = mod_sc.ingest_spotcheck()
        self.assertEqual(res_sc["verified"], 0)

    def test_master_chargers_no_duplicates_and_tata_isolated(self) -> None:
        master = gpd.read_parquet(PROCESSED_DIR / "chargers_master_maharashtra.parquet")
        self.assertEqual(int(master["station_uid"].duplicated().sum()), 0)
        self.assertFalse(master["sources"].str.contains("tata", case=False, na=False).any())

        ka_raw = gpd.read_parquet(PROCESSED_DIR / "karnataka" / "chargers_raw_karnataka.parquet")
        self.assertGreater(ka_raw["source"].nunique(), 1)

    def test_scored_districts_and_corridors_present(self) -> None:
        scored = gpd.read_parquet(PROCESSED_DIR / "mh_district_scored.parquet")
        self.assertEqual(len(scored), 35)
        for col in ("lens_a_score", "lens_b_2022_score", "lens_b_2024_score", "lens_c_2024_score", "gap_score_2024", "moran_i_global"):
            self.assertIn(col, scored.columns)
            self.assertFalse(scored[col].isna().any())

        self.assertTrue((scored["ev_fy30_conservative"] <= scored["ev_fy30_baseline"]).all())
        self.assertTrue((scored["ev_fy30_baseline"] <= scored["ev_fy30_accelerated"]).all())
        self.assertTrue((scored["chargers_needed_fy30_baseline"] >= 0).all())

        gaps = gpd.read_parquet(PROCESSED_DIR / "mh_corridor_gaps.parquet")
        corr_sum = pd.read_parquet(PROCESSED_DIR / "mh_corridor_summary.parquet")
        self.assertGreaterEqual(len(corr_sum), 10)
        self.assertIn("source", corr_sum.columns)
        self.assertEqual(str(gaps["crs_audited"].iloc[0]), "EPSG:32643")

    def test_mclp_sites_and_sensitivity_outputs(self) -> None:
        sites = gpd.read_parquet(PROCESSED_DIR / "mh_mclp_sites.parquet")
        self.assertGreater(len(sites), 0)
        self.assertFalse(sites["site_name"].str.contains("(fffff)", regex=False).any())
        ka_sites = gpd.read_parquet(PROCESSED_DIR / "karnataka" / "ka_mclp_sites.parquet")
        self.assertFalse(ka_sites["site_name"].str.contains("(fffff)", regex=False).any())

        stab = pd.read_csv(OUTPUTS_DIR / "rank_stability_maharashtra.csv")
        self.assertEqual(len(stab), 35)
        self.assertGreater(float(stab["kendall_tau_mean"].iloc[0]), 0.80)


if __name__ == "__main__":
    unittest.main()
