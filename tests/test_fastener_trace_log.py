from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from fastener_bolt_query.bolt_dict_deploy import BoltDictDeployService
from fastener_bolt_query.core import CatalogVault
from fastener_bolt_query.fastener_syngraph.contracts import RewriteTreeResult
from fastener_bolt_query.fastener_trace_log import FastenerTraceLogService
from fastener_bolt_query.tensile_block_gate.contracts import BlockedCandidate, CandidateSkuSpec, ComplianceVerdict
from fastener_bolt_query.torque_match_scorer.contracts import ScoredBoltCandidate, TorqueScoreCard


class TestFastenerTraceLog(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.vault = CatalogVault(Path(self._tmp.name) / "trace.db")
        self.dict_svc = BoltDictDeployService(self.vault)
        self.snap = Path(self._tmp.name) / "trace_snap.json"
        self.trace_svc = FastenerTraceLogService(self.vault, self.dict_svc, snapshot_path=str(self.snap))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _sample_inputs(self, edition_id: int, cfg_hash: str, allowed: bool = True) -> tuple[RewriteTreeResult, ComplianceVerdict, TorqueScoreCard]:
        tree = RewriteTreeResult(edition_id, cfg_hash, "M12x1.75-10.9", "10.9", (), (), (), False, False)
        approved = (
            (CandidateSkuSpec("SKU-1", "ISO4017 M12x1.75 10.9", "METRIC", 12.0, 1.75, "10.9", "dacromet", 108.0, "L1"),)
            if allowed
            else ()
        )
        blocked = (
            ()
            if allowed
            else (BlockedCandidate("SKU-88", "8.8", "L2", ("TENSILE_DOWNGRADE_FORBIDDEN",)),)
        )
        reasons = () if allowed else ("TENSILE_DOWNGRADE_FORBIDDEN",)
        verdict = ComplianceVerdict(edition_id, cfg_hash, "2026-12-05T12:00:00Z", approved, blocked, reasons, False)
        scored = (ScoredBoltCandidate("SKU-1", "ISO4017 M12x1.75 10.9", "10.9", 3.5, 1.0, 0.01, None),) if allowed else ()
        card = TorqueScoreCard(scored, (1.0,) if allowed else (), -3.5 if allowed else 999.0, not allowed, None if allowed else "NO_COMPLIANT_CANDIDATES", 1.25, -0.35)
        return tree, verdict, card

    def test_records_and_reads_receipt_from_sqlite(self) -> None:
        ed = self.dict_svc.active_edition()
        tree, verdict, card = self._sample_inputs(ed.edition_id, ed.config_hash, allowed=True)
        receipt = self.trace_svc.record_execution("M12x1.75 10.9", tree, verdict, card)
        self.assertTrue(receipt.allowed)
        self.assertEqual(receipt.top_sku_id, "SKU-1")
        recent = self.trace_svc.recent_receipts(limit=5)
        self.assertEqual(len(recent), 1)
        self.assertEqual(recent[0].receipt_id, receipt.receipt_id)

    def test_blocked_receipt_preserves_reason_codes(self) -> None:
        ed = self.dict_svc.active_edition()
        tree, verdict, card = self._sample_inputs(ed.edition_id, ed.config_hash, allowed=False)
        receipt = self.trace_svc.record_execution("M12x1.75 8.8", tree, verdict, card)
        self.assertFalse(receipt.allowed)
        self.assertIn("TENSILE_DOWNGRADE_FORBIDDEN", receipt.reason_codes)

    def test_summary_cache_hit_and_invalidation_on_deploy(self) -> None:
        # edition deployment invalidates summary cache and updates config_hash
        ed1 = self.dict_svc.active_edition()
        tree, verdict, card = self._sample_inputs(ed1.edition_id, ed1.config_hash, allowed=True)
        self.trace_svc.record_execution("M12x1.75 10.9", tree, verdict, card)

        s1 = self.trace_svc.edition_summary()
        s2 = self.trace_svc.edition_summary()
        self.assertFalse(s1.cache_hit)
        self.assertTrue(s2.cache_hit)
        self.assertEqual(s2.total_queries, 1)

        self.dict_svc.deploy_edition(ed1.edition_id, "ed-2", "10.9", [], [])
        self.assertEqual(self.trace_svc.cache_size(), 0)
        s3 = self.trace_svc.edition_summary()
        self.assertFalse(s3.cache_hit)
        self.assertEqual(s3.edition_id, 2)
        self.assertEqual(s3.total_queries, 0)

    def test_atomic_snapshot_json_exported(self) -> None:
        ed = self.dict_svc.active_edition()
        tree, verdict, card = self._sample_inputs(ed.edition_id, ed.config_hash, allowed=True)
        self.trace_svc.record_execution("M12x1.75 10.9", tree, verdict, card)
        self.assertTrue(self.snap.is_file())
        data = json.loads(self.snap.read_text(encoding="utf-8"))
        self.assertEqual(len(data["recent_receipts"]), 1)

    def test_record_clears_stale_summary_cache(self) -> None:
        ed = self.dict_svc.active_edition()
        _ = self.trace_svc.edition_summary()
        self.assertEqual(self.trace_svc.cache_size(), 1)
        tree, verdict, card = self._sample_inputs(ed.edition_id, ed.config_hash, allowed=True)
        self.trace_svc.record_execution("M12x1.75 10.9", tree, verdict, card)
        self.assertEqual(self.trace_svc.cache_size(), 0)

    def test_reason_histogram_counts_accurately(self) -> None:
        ed = self.dict_svc.active_edition()
        tree, verdict, card = self._sample_inputs(ed.edition_id, ed.config_hash, allowed=False)
        self.trace_svc.record_execution("q1", tree, verdict, card)
        self.trace_svc.record_execution("q2", tree, verdict, card)
        summary = self.trace_svc.edition_summary()
        self.assertEqual(summary.blocked_queries, 2)
        self.assertEqual(summary.reason_histogram["TENSILE_DOWNGRADE_FORBIDDEN"], 2)


if __name__ == "__main__":
    unittest.main()
