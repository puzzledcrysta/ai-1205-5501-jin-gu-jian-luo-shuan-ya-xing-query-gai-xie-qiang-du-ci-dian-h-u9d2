from __future__ import annotations

import unittest

from fastener_bolt_query.thread_pitch_lexer import ThreadPitchLexerService, ThreadTokenKind


class TestThreadPitchLexer(unittest.TestCase):
    def setUp(self) -> None:
        self.svc = ThreadPitchLexerService()

    def test_metric_standard_and_coarse_pitch(self) -> None:
        res = self.svc.tokenize("M12x1.75 10.9 外六角螺栓")
        self.assertEqual(res.thread_system, "METRIC")
        self.assertEqual(res.primary_diameter_mm, 12.0)
        self.assertEqual(res.primary_pitch_mm, 1.75)
        self.assertIn("10.9", res.detected_grades)

    def test_imperial_unc_fraction_parsing(self) -> None:
        res = self.svc.tokenize('UNC 1/2"-13 A490 heavy hex bolt')
        self.assertEqual(res.thread_system, "IMPERIAL")
        self.assertAlmostEqual(res.primary_diameter_mm or 0.0, 12.7, places=2)
        self.assertIn("A490", res.detected_grades)
        kinds = {sp.kind for sp in res.spans}
        self.assertIn(ThreadTokenKind.IMPERIAL_SPEC, kinds)

    def test_multibyte_cjk_fullwidth_zerowidth_utf8_offsets(self) -> None:
        # preserve original char & UTF-8 byte offsets across CJK, fullwidth & zero-width chars
        raw = "高强度\u200bＭ１２＊１．７５\ufeff １０．９级 达克罗"
        res = self.svc.tokenize(raw)
        self.assertGreaterEqual(res.zero_width_stripped, 2)
        self.assertGreater(res.fullwidth_folded, 0)
        metric_spans = [sp for sp in res.spans if sp.kind == ThreadTokenKind.METRIC_SPEC]
        self.assertEqual(len(metric_spans), 1)
        sp = metric_spans[0]
        self.assertEqual(raw[sp.char_start : sp.char_end], sp.raw_text)
        extracted = self.svc.extract_utf8_slice(raw, sp.byte_start, sp.byte_end)
        self.assertEqual(extracted, sp.raw_text)
        self.assertEqual(sp.normalized_token, "M12x1.75")

    def test_fine_pitch_and_tolerance_suffix(self) -> None:
        res = self.svc.tokenize("M10x1.25-6g 细牙 8.8级")
        metric_spans = [sp for sp in res.spans if sp.kind == ThreadTokenKind.METRIC_SPEC]
        self.assertEqual(metric_spans[0].normalized_token, "M10x1.25-6g")
        self.assertEqual(metric_spans[0].metadata["tolerance"], "6g")

    def test_mixed_metric_and_imperial_flagged(self) -> None:
        res = self.svc.tokenize("M12x1.75 替代 UNC 1/2-13")
        self.assertEqual(res.thread_system, "MIXED")

    def test_empty_query_rejected(self) -> None:
        with self.assertRaises(ValueError):
            self.svc.tokenize("   \u200b  ")


if __name__ == "__main__":
    unittest.main()
