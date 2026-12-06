from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from fastener_bolt_query.server import create_bolt_http_server


class TestLateRecallHttpApi(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "http_late.db"
        self.server = create_bolt_http_server(host="127.0.0.1", port=0, db_path=self.db_path)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._tmp.cleanup()

    def _post(self, path: str, payload: dict) -> tuple[int, dict]:
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=3) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))

    def _get(self, path: str) -> tuple[int, dict]:
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=3) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))

    def test_deploy_empty_recall_windows_clears_table(self) -> None:
        _, active = self._get("/api/v1/fastener/dict/active")
        self.assertGreater(len(active["recall_windows"]), 0)
        code, res = self._post(
            "/api/v1/fastener/dict/deploy",
            {
                "expected_version": active["edition_id"],
                "edition_tag": "ed-http-clear",
                "recall_windows": [],
            },
        )
        self.assertEqual(code, 200)
        self.assertTrue(res["recall_table_cleared"])
        _, active2 = self._get("/api/v1/fastener/dict/active")
        self.assertEqual(len(active2["recall_windows"]), 0)

    def test_inverted_window_rejected_422(self) -> None:
        _, active = self._get("/api/v1/fastener/dict/active")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._post(
                "/api/v1/fastener/dict/deploy",
                {
                    "expected_version": active["edition_id"],
                    "edition_tag": "ed-http-inverted",
                    "recall_windows": [
                        {
                            "batch_id": "LOT-BAD",
                            "reason": "BAD",
                            "effective_from_utc": "2026-12-31T00:00:00Z",
                            "retired_at_utc": "2026-12-01T00:00:00Z",
                        }
                    ],
                },
            )
        self.assertEqual(ctx.exception.code, 422)

    def test_unknown_grade_rejected_422(self) -> None:
        _, active = self._get("/api/v1/fastener/dict/active")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._post(
                "/api/v1/fastener/dict/deploy",
                {
                    "expected_version": active["edition_id"],
                    "edition_tag": "ed-http-unknown",
                    "min_allowed_grade": "99.9",
                    "recall_windows": [],
                },
            )
        self.assertEqual(ctx.exception.code, 422)

    def test_late_recall_receipt_disposition_endpoint(self) -> None:
        _, active = self._get("/api/v1/fastener/dict/active")
        # Clear recall table, release a query, then late recall arrives.
        self._post(
            "/api/v1/fastener/dict/deploy",
            {
                "expected_version": active["edition_id"],
                "edition_tag": "ed-http-clean",
                "recall_windows": [],
            },
        )
        _, rewrite = self._post(
            "/api/v1/fastener/rewrite",
            {"query": "M12x1.75 10.9 达克罗", "check_time_utc": "2026-12-05T10:00:00Z"},
        )
        self.assertTrue(rewrite["allowed"])
        receipt_id = rewrite["receipt_id"]

        _, active2 = self._get("/api/v1/fastener/dict/active")
        _, deploy = self._post(
            "/api/v1/fastener/dict/deploy",
            {
                "expected_version": active2["edition_id"],
                "edition_tag": "ed-http-late",
                "recall_windows": [
                    {
                        "batch_id": "LOT-2026-881A",
                        "reason": "BATCH_RECALLED_LATE",
                        "effective_from_utc": "2026-12-01T00:00:00Z",
                        "retired_at_utc": "2026-12-31T00:00:00Z",
                    }
                ],
            },
        )
        self.assertEqual(deploy["recall_reconciliation"]["dispositions_created"], 1)

        code, view = self._get(f"/api/v1/fastener/audit/receipt?receipt_id={receipt_id}")
        self.assertEqual(code, 200)
        self.assertTrue(view["receipt"]["allowed"])  # 原件记录不变
        self.assertTrue(view["receipt"]["invalidated"])
        self.assertFalse(view["receipt"]["releasable"])
        self.assertEqual(view["receipt"]["effective_release_conclusion"], "DO_NOT_RELEASE")
        self.assertEqual(len(view["dispositions"]), 1)

        code, recent = self._get("/api/v1/fastener/audit/recent?limit=5")
        self.assertEqual(code, 200)
        self.assertIsNotNone(recent["last_recall_reconciliation"])
        self.assertTrue(recent["release_policy"]["invalidated_receipts_are_not_releasable"])


if __name__ == "__main__":
    unittest.main()
