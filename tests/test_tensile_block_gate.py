from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from fastener_bolt_query.bolt_dict_deploy import BoltDictDeployService
from fastener_bolt_query.bolt_grade_norm import BoltGradeNormService
from fastener_bolt_query.core import CatalogVault
from fastener_bolt_query.tensile_block_gate import CandidateSkuSpec, TensileBlockGateService


def _sku(
    sku_id: str,
    grade: str = "10.9",
    coating: str = "dacromet",
    thread_system: str = "METRIC",
    batch_id: str = "LOT-OK-1",
) -> CandidateSkuSpec:
    return CandidateSkuSpec(
        sku_id=sku_id,
        spec_text=f"{sku_id} M12x1.75 {grade}",
        thread_system=thread_system,
        diameter_mm=12.0,
        pitch_mm=1.75,
        grade_code=grade,
        coating=coating,
        recommended_torque_nm=105.0,
        batch_id=batch_id,
    )


class TestTensileBlockGate(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.vault = CatalogVault(Path(self._tmp.name) / "gate.db")
        self.dict_svc = BoltDictDeployService(self.vault)
        self.grade_svc = BoltGradeNormService()
        self.gate = TensileBlockGateService(self.dict_svc, self.grade_svc)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_half_open_utc_recall_window_boundaries(self) -> None:
        # [effective_from_utc, retired_at_utc) half-open interval checks
        sku_recalled = _sku("S-REC", grade="10.9", batch_id="LOT-2026-RECALL-99")
        at_start = self.gate.screen_candidates([sku_recalled], "10.9", "METRIC", "2026-12-01T00:00:00Z")
        at_end = self.gate.screen_candidates([sku_recalled], "10.9", "METRIC", "2026-12-31T00:00:00Z")
        before_start = self.gate.screen_candidates([sku_recalled], "10.9", "METRIC", "2026-11-30T23:59:59Z")

        self.assertEqual(len(at_start.blocked_candidates), 1)
        self.assertIn("BATCH_RECALLED_HYDROGEN_EMBRITTLEMENT", at_start.all_reason_codes)
        self.assertEqual(len(at_end.approved_skus), 1)
        self.assertEqual(len(before_start.approved_skus), 1)

    def test_blocks_low_strength_substitution_against_query(self) -> None:
        low_sku = _sku("S-88", grade="8.8")
        ok_sku = _sku("S-109", grade="10.9")
        verdict = self.gate.screen_candidates([low_sku, ok_sku], "10.9", "METRIC", "2026-12-05T10:00:00Z")
        self.assertEqual([s.sku_id for s in verdict.approved_skus], ["S-109"])
        self.assertEqual(verdict.blocked_candidates[0].sku_id, "S-88")
        self.assertIn("TENSILE_DOWNGRADE_FORBIDDEN", verdict.blocked_candidates[0].reason_codes)

    def test_blocks_12_9_electro_zinc_hydrogen_embrittlement(self) -> None:
        risky = _sku("S-129-ZN", grade="12.9", coating="electro_zinc")
        safe = _sku("S-129-BO", grade="12.9", coating="black_oxide")
        verdict = self.gate.screen_candidates([risky, safe], "10.9", "METRIC", "2026-12-05T10:00:00Z")
        self.assertEqual([s.sku_id for s in verdict.approved_skus], ["S-129-BO"])
        self.assertIn("HYDROGEN_EMBRITTLEMENT_12_9_ZINC", verdict.all_reason_codes)

    def test_blocks_metric_imperial_cross_substitution(self) -> None:
        imp = _sku("S-IMP", grade="A490", thread_system="IMPERIAL")
        verdict = self.gate.screen_candidates([imp], "10.9", "METRIC", "2026-12-05T10:00:00Z")
        self.assertEqual(len(verdict.approved_skus), 0)
        self.assertIn("THREAD_SYSTEM_CROSS_MISMATCH", verdict.all_reason_codes)

    def test_edition_floor_elevation_invalidates_gate_cache(self) -> None:
        s88 = _sku("S-88", grade="8.8")
        first = self.gate.screen_candidates([s88], None, "METRIC", "2026-12-05T10:00:00Z")
        self.assertEqual(len(first.approved_skus), 1)
        active = self.dict_svc.active_edition()
        self.dict_svc.deploy_edition(
            expected_version=active.edition_id,
            edition_tag="ed-strict-10.9",
            min_allowed_grade="10.9",
            synonym_edges=[],
            recall_windows=[],
        )
        second = self.gate.screen_candidates([s88], None, "METRIC", "2026-12-05T10:00:00Z")
        self.assertFalse(second.cache_hit)
        self.assertEqual(len(second.approved_skus), 0)
        self.assertIn("BELOW_EDITION_MIN_TENSILE_FLOOR", second.all_reason_codes)

    def test_second_call_uses_cached_recall_index(self) -> None:
        s109 = _sku("S-109", grade="10.9")
        v1 = self.gate.screen_candidates([s109], "10.9", "METRIC", "2026-12-05T10:00:00Z")
        v2 = self.gate.screen_candidates([s109], "10.9", "METRIC", "2026-12-05T10:00:00Z")
        self.assertFalse(v1.cache_hit)
        self.assertTrue(v2.cache_hit)


if __name__ == "__main__":
    unittest.main()
