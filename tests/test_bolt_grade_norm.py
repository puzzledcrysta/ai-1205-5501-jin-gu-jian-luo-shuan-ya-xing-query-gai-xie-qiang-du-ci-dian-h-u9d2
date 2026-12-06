from __future__ import annotations

import unittest

from fastener_bolt_query.bolt_grade_norm import (
    BoltGradeNormService,
    PitchSeries,
    StrengthFamily,
)


class TestBoltGradeNorm(unittest.TestCase):
    def setUp(self) -> None:
        self.svc = BoltGradeNormService()

    def test_iso_grades_numeric_tensile_ordering(self) -> None:
        g88 = self.svc.normalize_grade("8.8级")
        g109 = self.svc.normalize_grade("10.9级")
        g129 = self.svc.normalize_grade("12.9")
        self.assertEqual(g88.tensile_min_mpa, 800)
        self.assertEqual(g109.tensile_min_mpa, 1040)
        self.assertEqual(g129.tensile_min_mpa, 1220)
        self.assertLess(g88.strength_tier, g109.strength_tier)
        self.assertLess(g109.strength_tier, g129.strength_tier)

    def test_astm_and_sae_aliases(self) -> None:
        a490 = self.svc.normalize_grade("ASTM A490", imperial_series="UNC")
        gr8 = self.svc.normalize_grade("Gr8", imperial_series="UNF")
        self.assertEqual(a490.family, StrengthFamily.ASTM_STRUCTURAL)
        self.assertEqual(a490.pitch_series, PitchSeries.COARSE)
        self.assertEqual(gr8.grade_code, "Grade 8")
        self.assertEqual(gr8.pitch_series, PitchSeries.FINE)

    def test_stainless_grade_mapping(self) -> None:
        a4 = self.svc.normalize_grade("316-80")
        self.assertEqual(a4.grade_code, "A4-80")
        self.assertEqual(a4.family, StrengthFamily.ISO_STAINLESS)
        self.assertEqual(a4.proof_load_mpa, 600)

    def test_pitch_series_metric_coarse_vs_fine(self) -> None:
        coarse = self.svc.normalize_grade("10.9", diameter_mm=12.0, pitch_mm=1.75)
        fine = self.svc.normalize_grade("10.9", diameter_mm=12.0, pitch_mm=1.25)
        self.assertEqual(coarse.pitch_series, PitchSeries.COARSE)
        self.assertEqual(fine.pitch_series, PitchSeries.FINE)

    def test_compare_strength_detects_downgrade(self) -> None:
        cmp_down = self.svc.compare_strength("10.9", "8.8")
        cmp_up = self.svc.compare_strength("8.8", "12.9")
        self.assertTrue(cmp_down.is_downgrade)
        self.assertFalse(cmp_down.is_upgrade)
        self.assertFalse(cmp_up.is_downgrade)
        self.assertTrue(cmp_up.is_upgrade)

    def test_unknown_grade_treated_as_unsafe_downgrade(self) -> None:
        unk = self.svc.normalize_grade("CUSTOM-X")
        self.assertFalse(unk.is_known)
        cmp_res = self.svc.compare_strength("8.8", "CUSTOM-X")
        self.assertTrue(cmp_res.is_downgrade)


if __name__ == "__main__":
    unittest.main()
