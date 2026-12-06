from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from fastener_bolt_query import FastenerBoltPipeline, load_sample_catalog
from fastener_bolt_query.bolt_dict_deploy import BoltDictDeployService
from fastener_bolt_query.core import (
    CatalogVault,
    RecallWindowValidationError,
    UnknownStrengthGradeError,
)
from fastener_bolt_query.fastener_trace_log import FastenerTraceLogService
from fastener_bolt_query.fastener_trace_log.contracts import (
    RELEASE_CONCLUSION_DO_NOT_RELEASE,
    RELEASE_CONCLUSION_RELEASE,
)


def _late_window(batch_id: str = "LOT-2026-881A", reason: str = "BATCH_RECALLED_LATE") -> dict[str, str]:
    return {
        "batch_id": batch_id,
        "reason": reason,
        "effective_from_utc": "2026-12-01T00:00:00Z",
        "retired_at_utc": "2026-12-31T00:00:00Z",
    }


class TestLateRecallDisposition(unittest.TestCase):
    """Late recall records must revoke historical release receipts without rewriting them."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "late_recall.db"
        self.vault = CatalogVault(self.db_path)
        self.dict_svc = BoltDictDeployService(self.vault)
        self.trace_svc = FastenerTraceLogService(self.vault, self.dict_svc)
        self.catalog = load_sample_catalog()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _release_clean_then_recall_late(self) -> tuple[str, dict]:
        # 1) Clear the seeded recall table so a release receipt can be produced.
        ed = self.dict_svc.active_edition()
        cleared = self.dict_svc.deploy_edition(
            expected_version=ed.edition_id,
            edition_tag="ed-no-recall",
            min_allowed_grade="8.8",
            synonym_edges=[e.as_dict() for e in ed.synonym_edges],
            recall_windows=[],
        )
        self.assertTrue(cleared.recall_table_cleared)

        # 2) Produce an approved receipt releasing two lots.
        ed2 = self.dict_svc.active_edition()
        tree = self._tree(ed2.edition_id, ed2.config_hash)
        verdict = self._verdict(
            ed2.edition_id,
            ed2.config_hash,
            approved=[
                ("BOLT-M12-109-ISO4017", "10.9", "LOT-2026-881A"),
                ("BOLT-M12-129-ISO4014", "12.9", "LOT-2026-904B"),
            ],
        )
        receipt = self.trace_svc.record_execution("M12x1.75 10.9", tree, verdict, self._card())
        self.assertTrue(receipt.allowed)

        # 3) Late recall record arrives for one released lot.
        late = self.dict_svc.deploy_edition(
            expected_version=ed2.edition_id,
            edition_tag="ed-late-recall",
            min_allowed_grade="8.8",
            synonym_edges=[e.as_dict() for e in ed2.synonym_edges],
            recall_windows=[_late_window()],
        )
        return receipt.receipt_id, late.recall_reconciliation

    def _tree(self, edition_id: int, cfg_hash: str):
        from fastener_bolt_query.fastener_syngraph.contracts import RewriteTreeResult

        return RewriteTreeResult(edition_id, cfg_hash, "M12x1.75-10.9", "10.9", (), (), (), False, False)

    def _verdict(self, edition_id: int, cfg_hash: str, approved):
        from fastener_bolt_query.tensile_block_gate.contracts import CandidateSkuSpec, ComplianceVerdict

        skus = tuple(
            CandidateSkuSpec(sku, f"{sku} M12", "METRIC", 12.0, 1.75, grade, "dacromet", 108.0, batch)
            for sku, grade, batch in approved
        )
        return ComplianceVerdict(edition_id, cfg_hash, "2026-12-05T10:00:00Z", skus, (), (), False)

    def _card(self):
        from fastener_bolt_query.torque_match_scorer.contracts import ScoredBoltCandidate, TorqueScoreCard

        scored = (ScoredBoltCandidate("BOLT-M12-109-ISO4017", "ISO4017 M12x1.75 10.9", "10.9", 3.5, 1.0, 0.01, None),)
        return TorqueScoreCard(scored, (1.0,), -3.5, False, None, 1.25, -0.35)

    def test_late_recall_revokes_hit_receipt_but_original_row_intact(self) -> None:
        receipt_id, recon = self._release_clean_then_recall_late()
        self.assertIsNotNone(recon)
        self.assertEqual(recon["dispositions_created"], 1)
        self.assertEqual(recon["receipts_invalidated"], 1)
        self.assertIn("BOLT-M12-109-ISO4017", recon["revoked_sku_ids"])

        view = self.trace_svc.receipt_disposition_view(receipt_id)
        stored = view["receipt"]
        # 原件保持原样：stored allowed flag still reports the historical decision.
        self.assertTrue(stored["allowed"])
        self.assertTrue(stored["invalidated"])
        self.assertEqual(stored["effective_release_conclusion"], RELEASE_CONCLUSION_DO_NOT_RELEASE)
        self.assertTrue(stored["revoked_sku_ids"])
        self.assertFalse(stored["releasable"])
        # 失效依据以原因码显式呈现，避免旧凭据继续被引用。
        self.assertIn("HIT_CANDIDATES_REVOKED", stored["invalidation_reason_codes"])
        self.assertIn("BATCH_RECALLED_LATE", stored["invalidation_reason_codes"])
        # 另记失效依据：separate disposition rows capture the recall basis.
        self.assertEqual(len(view["dispositions"]), 1)
        self.assertEqual(view["dispositions"][0]["batch_id"], "LOT-2026-881A")
        self.assertEqual(view["dispositions"][0]["release_conclusion"], RELEASE_CONCLUSION_DO_NOT_RELEASE)
        with self.vault.read_conn() as conn:
            row = conn.execute(
                "SELECT allowed FROM fastener_trace_entries WHERE receipt_id = ?", (receipt_id,)
            ).fetchone()
        self.assertEqual(int(row["allowed"]), 1)

    def test_unmatched_candidates_carryover_explained(self) -> None:
        receipt_id, recon = self._release_clean_then_recall_late()
        self.assertTrue(recon["unmatched_candidates_carryover_allowed"])
        self.assertEqual(recon["retained_sku_ids"], ["BOLT-M12-129-ISO4014"])
        view = self.trace_svc.receipt_disposition_view(receipt_id)
        stored = view["receipt"]
        # 命中项被作废，未命中候选可沿用；回执仍出具“不得放行”结论。
        self.assertEqual(stored["retained_sku_ids"], ["BOLT-M12-129-ISO4014"])
        self.assertTrue(stored["unmatched_candidates_carryover_allowed"])
        # 处置记录本身也留存未命中候选名单，供复评沿用。
        self.assertEqual(view["dispositions"][0]["retained_sku_ids"], ["BOLT-M12-129-ISO4014"])

    def test_retry_same_batch_not_double_revoked(self) -> None:
        _receipt_id, recon = self._release_clean_then_recall_late()
        self.assertEqual(recon["dispositions_created"], 1)
        ed = self.dict_svc.active_edition()
        retry = self.dict_svc.deploy_edition(
            expected_version=ed.edition_id,
            edition_tag="ed-late-retry",
            min_allowed_grade="8.8",
            synonym_edges=[e.as_dict() for e in ed.synonym_edges],
            recall_windows=[_late_window()],
        )
        self.assertEqual(retry.recall_reconciliation["dispositions_created"], 0)
        self.assertEqual(retry.recall_reconciliation["duplicates_suppressed"], 1)
        with self.vault.read_conn() as conn:
            count = conn.execute(
                "SELECT COUNT(*) FROM fastener_recall_dispositions WHERE receipt_id = ?",
                (_receipt_id,),
            ).fetchone()[0]
        self.assertEqual(int(count), 1)

    def test_rollback_cannot_resurrect_invalidated_receipt(self) -> None:
        receipt_id, _recon = self._release_clean_then_recall_late()
        # Roll back to the pre-recall edition that never contained the recall window.
        active = self.dict_svc.active_edition()
        rollback = self.dict_svc.rollback_edition(expected_version=active.edition_id, target_edition_id=1)
        self.assertEqual(rollback.edition.edition_id, 1)
        view = self.trace_svc.receipt_disposition_view(receipt_id)
        self.assertTrue(view["receipt"]["invalidated"])
        self.assertEqual(
            view["receipt"]["effective_release_conclusion"], RELEASE_CONCLUSION_DO_NOT_RELEASE
        )
        self.assertEqual(len(view["dispositions"]), 1)

    def test_non_hit_receipt_stays_releasable(self) -> None:
        reflection = self._tree(*self._edition_key())
        verdict = self._verdict(
            *self._edition_key(),
            approved=[("BOLT-M12-129-ISO4014", "12.9", "LOT-2026-904B")],
        )
        receipt = self.trace_svc.record_execution("M12x1.75 12.9", reflection, verdict, self._card())
        ed = self.dict_svc.active_edition()
        late = self.dict_svc.deploy_edition(
            expected_version=ed.edition_id,
            edition_tag="ed-late-nohit",
            min_allowed_grade="8.8",
            synonym_edges=[e.as_dict() for e in ed.synonym_edges],
            recall_windows=[_late_window()],
        )
        self.assertEqual(late.recall_reconciliation["dispositions_created"], 0)
        view = self.trace_svc.receipt_disposition_view(receipt.receipt_id)
        self.assertFalse(view["receipt"]["invalidated"])
        self.assertEqual(view["receipt"]["effective_release_conclusion"], RELEASE_CONCLUSION_RELEASE)

    def _edition_key(self) -> tuple[int, str]:
        ed = self.dict_svc.active_edition()
        return ed.edition_id, ed.config_hash

    def test_late_recall_does_not_touch_blocked_receipt(self) -> None:
        ed = self.dict_svc.active_edition()
        verdict = self._verdict(ed.edition_id, ed.config_hash, approved=[])
        receipt = self.trace_svc.record_execution("M16 12.9", self._tree(ed.edition_id, ed.config_hash), verdict, self._card())
        self.assertFalse(receipt.allowed)
        late = self.dict_svc.deploy_edition(
            expected_version=ed.edition_id,
            edition_tag="ed-late-blocked",
            min_allowed_grade="8.8",
            synonym_edges=[e.as_dict() for e in ed.synonym_edges],
            recall_windows=[_late_window()],
        )
        self.assertEqual(late.recall_reconciliation["dispositions_created"], 0)
        view = self.trace_svc.receipt_disposition_view(receipt.receipt_id)
        self.assertFalse(view["receipt"]["invalidated"])


class TestRecallTableDeployValidation(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.vault = CatalogVault(Path(self._tmp.name) / "deploy.db")
        self.svc = BoltDictDeployService(self.vault)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_empty_recall_table_clears_previous_table(self) -> None:
        ed = self.svc.active_edition()
        self.assertEqual(len(ed.recall_windows), 1)
        res = self.svc.deploy_edition(
            expected_version=ed.edition_id,
            edition_tag="ed-clear-recall",
            min_allowed_grade="8.8",
            synonym_edges=[],
            recall_windows=[],
        )
        self.assertTrue(res.recall_table_cleared)
        self.assertEqual(len(res.edition.recall_windows), 0)

    def test_inverted_recall_window_rejected_without_state_change(self) -> None:
        ed = self.svc.active_edition()
        with self.assertRaises(RecallWindowValidationError):
            self.svc.deploy_edition(
                expected_version=ed.edition_id,
                edition_tag="ed-inverted",
                min_allowed_grade="8.8",
                synonym_edges=[],
                recall_windows=[
                    {
                        "batch_id": "LOT-BAD",
                        "reason": "BAD_WINDOW",
                        "effective_from_utc": "2026-12-31T00:00:00Z",
                        "retired_at_utc": "2026-12-01T00:00:00Z",
                    }
                ],
            )
        # Rejection is atomic: active edition and revision are unchanged.
        self.assertEqual(self.svc.active_edition().edition_id, ed.edition_id)

    def test_unknown_strength_grade_rejected(self) -> None:
        ed = self.svc.active_edition()
        with self.assertRaises(UnknownStrengthGradeError):
            self.svc.deploy_edition(
                expected_version=ed.edition_id,
                edition_tag="ed-unknown-grade",
                min_allowed_grade="99.9",
                synonym_edges=[],
                recall_windows=[],
            )
        self.assertEqual(self.svc.active_edition().edition_id, ed.edition_id)

    def test_unknown_synonym_edge_grade_rejected(self) -> None:
        ed = self.svc.active_edition()
        with self.assertRaises(UnknownStrengthGradeError):
            self.svc.deploy_edition(
                expected_version=ed.edition_id,
                edition_tag="ed-unknown-edge",
                min_allowed_grade="8.8",
                synonym_edges=[{"src": "A", "dst": "B", "grade": "X99"}],
                recall_windows=[],
            )


class TestLateRecallEndToEnd(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.pipe = FastenerBoltPipeline(Path(self._tmp.name) / "e2e_late.db", snapshot_dir=self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_pipeline_release_then_late_recall_marks_not_releasable(self) -> None:
        ed = self.pipe.dict_deploy.active_edition()
        # Clear recall table, then release a clean query.
        self.pipe.dict_deploy.deploy_edition(
            expected_version=ed.edition_id,
            edition_tag="ed-clean",
            min_allowed_grade="8.8",
            synonym_edges=[e.as_dict() for e in ed.synonym_edges],
            recall_windows=[],
        )
        res = self.pipe.process_query(
            "M12x1.75 10.9 达克罗",
            candidates=load_sample_catalog(),
            check_time_utc="2026-12-05T10:00:00Z",
        )
        self.assertTrue(res["allowed"])
        receipt_id = res["receipt_id"]

        # Late recall for one of the released lots arrives with a new deployment.
        ed2 = self.pipe.dict_deploy.active_edition()
        late = self.pipe.dict_deploy.deploy_edition(
            expected_version=ed2.edition_id,
            edition_tag="ed-late-e2e",
            min_allowed_grade="8.8",
            synonym_edges=[e.as_dict() for e in ed2.synonym_edges],
            recall_windows=[_late_window()],
        )
        self.assertEqual(late.recall_reconciliation["dispositions_created"], 1)

        view = self.pipe.trace_log.receipt_disposition_view(receipt_id)
        self.assertTrue(view["receipt"]["invalidated"])
        self.assertEqual(
            view["receipt"]["effective_release_conclusion"], RELEASE_CONCLUSION_DO_NOT_RELEASE
        )
        # Unmatched candidates cannot be released under the old credential either
        # until re-evaluated; the receipt makes the carryover state explicit.
        recent = self.pipe.trace_log.recent_receipts(limit=5)
        self.assertEqual(recent[0].receipt_id, receipt_id)
        self.assertTrue(recent[0].invalidated)


if __name__ == "__main__":
    unittest.main()
