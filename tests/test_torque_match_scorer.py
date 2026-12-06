from __future__ import annotations

import decimal
import math
import unittest

from fastener_bolt_query.fastener_syngraph.contracts import RewriteTreeResult
from fastener_bolt_query.tensile_block_gate.contracts import CandidateSkuSpec
from fastener_bolt_query.thread_pitch_lexer import ThreadPitchLexerService
from fastener_bolt_query.torque_match_scorer import TorqueMatchScorerService


class TestTorqueMatchScorer(unittest.TestCase):
    def setUp(self) -> None:
        self.scorer = TorqueMatchScorerService(temperature=1.25, ood_cutoff=-0.35)
        self.lexer = ThreadPitchLexerService()

    def test_extreme_logits_softmax_decimal_parity(self) -> None:
        # +/-500 extreme logits must not overflow and match 60-digit Decimal within 1e-6
        logits = [-500.0, 498.5, 500.0, -499.0]
        probs = self.scorer.calibrated_softmax(logits, temperature=1.0)

        with decimal.localcontext() as ctx:
            ctx.prec = 60
            dec_exps = [decimal.Decimal(str(x)).exp() for x in logits]
            dec_sum = sum(dec_exps)
            dec_probs = [float(val / dec_sum) for val in dec_exps]

        self.assertAlmostEqual(sum(probs), 1.0, places=9)
        for p_got, p_ref in zip(probs, dec_probs):
            self.assertLess(abs(p_got - p_ref), 1e-6)

    def test_ood_free_energy_rejects_non_fastener_query(self) -> None:
        # non-fastener query and weak logits rejected via free energy / OOD guard
        lexed = self.lexer.tokenize("草莓味酸奶 300ml 冷链")
        empty_tree = RewriteTreeResult(1, "hash", "NONE", "8.8", (), (), (), False, False)
        card = self.scorer.score(lexed, empty_tree, [], requested_torque_nm=None)
        self.assertTrue(card.is_ood)
        self.assertEqual(card.ood_reason, "OOD_NO_FASTENER_SIGNAL")

    def test_free_energy_exceeds_cutoff_for_mismatched_skus(self) -> None:
        lexed = self.lexer.tokenize("M30x3.5 10.9 螺栓")
        empty_tree = RewriteTreeResult(1, "hash", "M30x3.5-10.9", "10.9", (), (), (), False, False)
        far_sku = CandidateSkuSpec(
            sku_id="BOLT-M6",
            spec_text="M6x1.0 8.8",
            thread_system="METRIC",
            diameter_mm=6.0,
            pitch_mm=1.0,
            grade_code="8.8",
            coating="plain",
            recommended_torque_nm=10.0,
            batch_id="LOT-1",
        )
        card = self.scorer.score(lexed, empty_tree, [far_sku], requested_torque_nm=900.0)
        self.assertTrue(card.is_ood)
        self.assertGreater(card.free_energy, card.ood_cutoff)

    def test_in_distribution_match_produces_valid_ranking(self) -> None:
        lexed = self.lexer.tokenize("M12x1.75 10.9 达克罗")
        empty_tree = RewriteTreeResult(1, "hash", "M12x1.75-10.9", "10.9", (), (), (), False, False)
        skus = [
            CandidateSkuSpec("SKU-BEST", "ISO4017 M12x1.75 10.9", "METRIC", 12.0, 1.75, "10.9", "dacromet", 108.0, "L1"),
            CandidateSkuSpec("SKU-ALT", "ISO4014 M12x1.75 12.9", "METRIC", 12.0, 1.75, "12.9", "black_oxide", 126.0, "L2"),
        ]
        card = self.scorer.score(lexed, empty_tree, skus, requested_torque_nm=106.0)
        self.assertFalse(card.is_ood)
        self.assertEqual(card.scored_candidates[0].sku_id, "SKU-BEST")
        self.assertAlmostEqual(sum(card.probabilities), 1.0, places=6)

    def test_logsumexp_empty_returns_neg_inf(self) -> None:
        self.assertEqual(self.scorer.logsumexp([]), -math.inf)

    def test_non_positive_temperature_raises(self) -> None:
        with self.assertRaises(ValueError):
            self.scorer.calibrated_softmax([1.0, 2.0], temperature=0.0)


if __name__ == "__main__":
    unittest.main()
