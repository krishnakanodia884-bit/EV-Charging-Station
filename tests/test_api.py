"""End-to-end multi-state API integration tests for FastAPI routers."""

from __future__ import annotations

import time
import unittest

from fastapi.testclient import TestClient

from backend.main import app


class TestAPI(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.cm = TestClient(app)
        cls.client = cls.cm.__enter__()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.cm.__exit__(None, None, None)

    def test_health_and_meta(self) -> None:
        r = self.client.get("/api/health")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["districts_loaded"], 35)
        self.assertLess(body["ahp_consistency_ratio"], 0.10)

        rk = self.client.get("/api/health?state=karnataka")
        self.assertEqual(rk.status_code, 200)
        self.assertEqual(rk.json()["districts_loaded"], 29)

        rm = self.client.get("/api/meta")
        self.assertEqual(rm.status_code, 200)
        self.assertIn("ahp_default_weights", rm.json())
        self.assertIn("karnataka", rm.json()["data_origins"]["available_states"])

        rmeth = self.client.get("/docs/methodology")
        self.assertEqual(rmeth.status_code, 200)
        self.assertIn("Known Limitations", rmeth.text)

        rsnap = self.client.get("/offline_snapshot.js")
        self.assertEqual(rsnap.status_code, 200)
        self.assertIn("__OFFLINE_SNAPSHOT__", rsnap.text)

    def test_districts_live_reweight_and_latency(self) -> None:
        t0 = time.perf_counter()
        r = self.client.get("/api/districts?w_a=0.5&w_b=0.2&w_c=0.3&norm=2022&scenario=accelerated")
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.assertEqual(r.status_code, 200)
        self.assertLess(elapsed_ms, 300.0)
        feats = r.json()["features"]
        self.assertEqual(len(feats), 35)
        self.assertIn("live_ahp_score", feats[0]["properties"])
        self.assertIn("MoP 2022", feats[0]["properties"]["active_norm"])

        rka = self.client.get("/api/districts?state=karnataka&norm=2024&scenario=baseline")
        self.assertEqual(rka.status_code, 200)
        self.assertEqual(len(rka.json()["features"]), 29)

        rd = self.client.get("/api/districts/Pune")
        self.assertEqual(rd.status_code, 200)
        self.assertEqual(rd.json()["district"], "Pune")
        self.assertEqual(len(rd.json()["forecast"]), 3)

        rdka = self.client.get("/api/districts/Bangalore?state=karnataka")
        self.assertEqual(rdka.status_code, 200)

        r404 = self.client.get("/api/districts/NotARealDistrict")
        self.assertEqual(r404.status_code, 404)

    def test_chargers_tata_h3_and_corridors(self) -> None:
        rc = self.client.get("/api/chargers?district=Pune&limit=50")
        self.assertEqual(rc.status_code, 200)
        self.assertGreater(rc.json()["total"], 0)

        rck = self.client.get("/api/chargers?state=karnataka&limit=50")
        self.assertEqual(rck.status_code, 200)
        self.assertGreater(rck.json()["total"], 0)

        rt = self.client.get("/api/tata-overlay")
        self.assertEqual(rt.status_code, 200)
        self.assertGreater(len(rt.json()["features"]), 200)

        rh = self.client.get("/api/h3?district=Pune&norm=2024")
        self.assertEqual(rh.status_code, 200)
        self.assertGreater(len(rh.json()["features"]), 0)

        rcorr = self.client.get("/api/corridors")
        self.assertEqual(rcorr.status_code, 200)
        self.assertGreaterEqual(len(rcorr.json()["summary"]), 10)

        rcorr_k = self.client.get("/api/corridors?state=karnataka")
        self.assertEqual(rcorr_k.status_code, 200)
        self.assertGreaterEqual(len(rcorr_k.json()["summary"]), 8)

        rc1 = self.client.get("/api/corridors/NH-48")
        self.assertEqual(rc1.status_code, 200)

    def test_forecast_requirements_sites_and_exports(self) -> None:
        rf = self.client.get("/api/forecast?district=Nagpur&scenario=baseline")
        self.assertEqual(rf.status_code, 200)
        self.assertEqual(rf.json()["count"], 1)

        rr = self.client.get("/api/requirements?level=city&scenario=baseline")
        self.assertEqual(rr.status_code, 200)
        self.assertGreater(len(rr.json()["rows"]), 0)

        rs = self.client.get("/api/sites?level=state&budget=35&radius=2.5")
        self.assertEqual(rs.status_code, 200)
        self.assertGreater(len(rs.json()["geojson"]["features"]), 0)

        rsk = self.client.get("/api/sites?state=karnataka&level=state&budget=10&radius=2.5")
        self.assertEqual(rsk.status_code, 200)
        self.assertEqual(len(rsk.json()["geojson"]["features"]), 10)

        for ep in (
            "/api/export/csv",
            "/api/export/csv?state=karnataka",
            "/api/export/xlsx",
            "/api/export/geojson",
            "/api/export/report.pdf",
        ):
            rexp = self.client.get(ep)
            self.assertEqual(rexp.status_code, 200)
            self.assertGreater(len(rexp.content), 100)


if __name__ == "__main__":
    unittest.main()
