from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from fastener_bolt_query import FastenerBoltPipeline, load_sample_catalog
from fastener_bolt_query.server import create_bolt_http_server


class TestEndToEndFastenerBoltQuery(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "e2e_bolt.db"
        self.pipe = FastenerBoltPipeline(self.db_path, snapshot_dir=self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_full_pipeline_metric_and_imperial_queries(self) -> None:
        catalog = load_sample_catalog()
        res_m = self.pipe.process_query(
            "Ｍ１２×１．７５\u200b 10.9级 达克罗",
            candidates=catalog,
            requested_torque_nm=106.0,
        )
        self.assertTrue(res_m["allowed"])
        self.assertEqual(res_m["score_card"]["scored_candidates"][0]["sku_id"], "BOLT-M12-109-ISO4017")
        res_imp = self.pipe.process_query('UNC 1/2"-13 A490', candidates=catalog, requested_torque_nm=145.0)
        self.assertTrue(res_imp["allowed"])
        self.assertEqual(res_imp["score_card"]["scored_candidates"][0]["sku_id"], "BOLT-UNC-12-A490")

    def test_edition_deploy_propagates_across_three_downstream_modules(self) -> None:
        # Warm caches in fastener_syngraph, tensile_block_gate, and fastener_trace_log
        self.pipe.process_query("M12x1.75 10.9")
        _ = self.pipe.trace_log.edition_summary()
        self.assertEqual(self.pipe.syngraph.cache_size(), 1)
        self.assertEqual(self.pipe.block_gate.cache_size(), 1)
        self.assertEqual(self.pipe.trace_log.cache_size(), 1)

        ed1 = self.pipe.dict_deploy.active_edition()
        deploy_res = self.pipe.dict_deploy.deploy_edition(
            expected_version=ed1.edition_id,
            edition_tag="ed-e2e-r2",
            min_allowed_grade="10.9",
            synonym_edges=[e.as_dict() for e in ed1.synonym_edges],
            recall_windows=[r.as_dict() for r in ed1.recall_windows],
        )
        self.assertEqual(
            set(deploy_res.notified_consumers),
            {"fastener_syngraph", "tensile_block_gate", "fastener_trace_log"},
        )
        self.assertEqual(self.pipe.syngraph.cache_size(), 0)
        self.assertEqual(self.pipe.block_gate.cache_size(), 0)
        self.assertEqual(self.pipe.trace_log.cache_size(), 0)
        self.assertEqual(self.pipe.syngraph.invalidation_events, 1)
        self.assertEqual(self.pipe.block_gate.invalidation_events, 1)
        self.assertEqual(self.pipe.trace_log.invalidation_events, 1)

    def test_cli_demo_exits_zero_and_returns_valid_json(self) -> None:
        root = Path(__file__).resolve().parents[1]
        proc = subprocess.run(
            [sys.executable, "-m", "fastener_bolt_query.cli", "demo"],
            cwd=str(root),
            env={"PYTHONPATH": str(root / "src"), "PATH": "/usr/bin:/bin:/usr/local/bin"},
            capture_output=True,
            text=True,
            check=True,
        )
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["mode"], "demo")
        self.assertEqual(len(payload["notified_consumers"]), 3)

    def test_cli_degraded_exits_zero_and_captures_conflict(self) -> None:
        root = Path(__file__).resolve().parents[1]
        proc = subprocess.run(
            [sys.executable, "-m", "fastener_bolt_query.cli", "degraded"],
            cwd=str(root),
            env={"PYTHONPATH": str(root / "src"), "PATH": "/usr/bin:/bin:/usr/local/bin"},
            capture_output=True,
            text=True,
            check=True,
        )
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["mode"], "degraded")
        self.assertTrue(payload["stale_version_rejected"])

    def test_http_server_endpoints_and_conflict_status(self) -> None:
        server = create_bolt_http_server(host="127.0.0.1", port=0, db_path=self.db_path)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                health = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(health["status"], "healthy")

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/routes", timeout=3) as resp:
                routes = json.loads(resp.read().decode("utf-8"))
                self.assertGreaterEqual(len(routes["routes"]), 8)

            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/v1/fastener/rewrite",
                data=json.dumps({"query": "M12x1.75 10.9 达克罗"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=3) as resp:
                rw = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(rw["allowed"])

            # Stale deploy returns HTTP 409 Conflict
            stale_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/v1/fastener/dict/deploy",
                data=json.dumps({"expected_version": 999, "edition_tag": "bad"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as err_ctx:
                urllib.request.urlopen(stale_req, timeout=3)
            self.assertEqual(err_ctx.exception.code, 409)
        finally:
            server.shutdown()
            server.server_close()

    def test_persistence_survives_pipeline_restart(self) -> None:
        ed1 = self.pipe.dict_deploy.active_edition()
        self.pipe.dict_deploy.deploy_edition(
            expected_version=ed1.edition_id,
            edition_tag="ed-persisted",
            min_allowed_grade="10.9",
            synonym_edges=[],
            recall_windows=[],
        )
        restarted = FastenerBoltPipeline(self.db_path)
        self.assertEqual(restarted.dict_deploy.active_edition().edition_tag, "ed-persisted")


if __name__ == "__main__":
    unittest.main()
