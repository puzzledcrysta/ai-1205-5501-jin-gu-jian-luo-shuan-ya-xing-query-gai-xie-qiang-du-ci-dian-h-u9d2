from __future__ import annotations

import re

from .contracts import GradeComparison, NormalizedBoltGrade, PitchSeries, StrengthFamily

GRADE_SPECS: dict[str, dict[str, object]] = {
    "4.8": {
        "family": StrengthFamily.ISO_CARBON,
        "tensile": 420,
        "yield": 340,
        "proof": 310,
        "tier": 1,
        "h_sensitive": False,
    },
    "6.8": {
        "family": StrengthFamily.ISO_CARBON,
        "tensile": 600,
        "yield": 480,
        "proof": 440,
        "tier": 2,
        "h_sensitive": False,
    },
    "A307": {
        "family": StrengthFamily.ASTM_STRUCTURAL,
        "tensile": 414,
        "yield": 248,
        "proof": 225,
        "tier": 1,
        "h_sensitive": False,
    },
    "A2-70": {
        "family": StrengthFamily.ISO_STAINLESS,
        "tensile": 700,
        "yield": 450,
        "proof": 450,
        "tier": 3,
        "h_sensitive": False,
    },
    "A4-80": {
        "family": StrengthFamily.ISO_STAINLESS,
        "tensile": 800,
        "yield": 600,
        "proof": 600,
        "tier": 4,
        "h_sensitive": False,
    },
    "8.8": {
        "family": StrengthFamily.ISO_CARBON,
        "tensile": 800,
        "yield": 640,
        "proof": 580,
        "tier": 4,
        "h_sensitive": False,
    },
    "Grade 5": {
        "family": StrengthFamily.SAE_IMPERIAL,
        "tensile": 827,
        "yield": 634,
        "proof": 586,
        "tier": 4,
        "h_sensitive": False,
    },
    "A325": {
        "family": StrengthFamily.ASTM_STRUCTURAL,
        "tensile": 827,
        "yield": 634,
        "proof": 586,
        "tier": 4,
        "h_sensitive": False,
    },
    "10.9": {
        "family": StrengthFamily.ISO_CARBON,
        "tensile": 1040,
        "yield": 940,
        "proof": 830,
        "tier": 5,
        "h_sensitive": True,
    },
    "Grade 8": {
        "family": StrengthFamily.SAE_IMPERIAL,
        "tensile": 1034,
        "yield": 896,
        "proof": 827,
        "tier": 5,
        "h_sensitive": True,
    },
    "A490": {
        "family": StrengthFamily.ASTM_STRUCTURAL,
        "tensile": 1034,
        "yield": 896,
        "proof": 827,
        "tier": 5,
        "h_sensitive": True,
    },
    "12.9": {
        "family": StrengthFamily.ISO_CARBON,
        "tensile": 1220,
        "yield": 1100,
        "proof": 970,
        "tier": 6,
        "h_sensitive": True,
    },
}

GRADE_SYNONYMS: dict[str, str] = {
    "8.8级": "8.8",
    "10.9级": "10.9",
    "12.9级": "12.9",
    "4.8级": "4.8",
    "6.8级": "6.8",
    "GR5": "Grade 5",
    "GR8": "Grade 8",
    "GRADE5": "Grade 5",
    "GRADE8": "Grade 8",
    "SAE5": "Grade 5",
    "SAE8": "Grade 8",
    "ASTM A325": "A325",
    "ASTM A490": "A490",
    "ASTM A307": "A307",
    "304-70": "A2-70",
    "316-80": "A4-80",
}

COARSE_PITCH_TABLE: dict[float, float] = {
    4.0: 0.7,
    5.0: 0.8,
    6.0: 1.0,
    8.0: 1.25,
    10.0: 1.5,
    12.0: 1.75,
    14.0: 2.0,
    16.0: 2.0,
    20.0: 2.5,
    24.0: 3.0,
    30.0: 3.5,
}


class BoltGradeCanonicalizer:
    """Normalizes bolt grade identifiers and classifies thread pitch series."""

    def canonical_code(self, raw_grade: str) -> str:
        cleaned = re.sub(r"\s+", " ", raw_grade.strip())
        upper = cleaned.upper()
        if cleaned in GRADE_SPECS:
            return cleaned
        if upper in GRADE_SPECS:
            return upper
        if cleaned in GRADE_SYNONYMS:
            return GRADE_SYNONYMS[cleaned]
        if upper in GRADE_SYNONYMS:
            return GRADE_SYNONYMS[upper]
        stripped = cleaned.rstrip("级")
        if stripped in GRADE_SPECS:
            return stripped
        return cleaned

    def classify_pitch(
        self,
        diameter_mm: float | None,
        pitch_mm: float | None,
        imperial_series: str | None = None,
    ) -> PitchSeries:
        if imperial_series:
            series_up = imperial_series.upper()
            if series_up == "UNC":
                return PitchSeries.COARSE
            if series_up == "UNF":
                return PitchSeries.FINE
            if series_up == "UNEF":
                return PitchSeries.EXTRA_FINE
        if diameter_mm is None or pitch_mm is None:
            return PitchSeries.UNKNOWN
        std_coarse = COARSE_PITCH_TABLE.get(round(diameter_mm, 1))
        if std_coarse is None:
            return PitchSeries.COARSE if pitch_mm >= 1.5 else PitchSeries.FINE
        if abs(pitch_mm - std_coarse) <= 0.05:
            return PitchSeries.COARSE
        if pitch_mm < std_coarse * 0.65:
            return PitchSeries.EXTRA_FINE
        if pitch_mm < std_coarse:
            return PitchSeries.FINE
        return PitchSeries.COARSE

    def normalize(
        self,
        raw_grade: str,
        diameter_mm: float | None = None,
        pitch_mm: float | None = None,
        imperial_series: str | None = None,
    ) -> NormalizedBoltGrade:
        code = self.canonical_code(raw_grade)
        pitch_series = self.classify_pitch(diameter_mm, pitch_mm, imperial_series)
        spec = GRADE_SPECS.get(code)
        if spec is None:
            return NormalizedBoltGrade(
                grade_code=code,
                family=StrengthFamily.UNKNOWN,
                tensile_min_mpa=0,
                yield_mpa=0,
                proof_load_mpa=0,
                strength_tier=0,
                pitch_series=pitch_series,
                hydrogen_sensitive=False,
                is_known=False,
            )
        return NormalizedBoltGrade(
            grade_code=code,
            family=spec["family"],  # type: ignore[arg-type]
            tensile_min_mpa=int(spec["tensile"]),  # type: ignore[arg-type]
            yield_mpa=int(spec["yield"]),  # type: ignore[arg-type]
            proof_load_mpa=int(spec["proof"]),  # type: ignore[arg-type]
            strength_tier=int(spec["tier"]),  # type: ignore[arg-type]
            pitch_series=pitch_series,
            hydrogen_sensitive=bool(spec["h_sensitive"]),
            is_known=True,
        )

    def compare(self, source_grade: str, target_grade: str) -> GradeComparison:
        src = self.normalize(source_grade)
        dst = self.normalize(target_grade)
        delta = dst.tensile_min_mpa - src.tensile_min_mpa
        is_downgrade = (
            (not src.is_known or not dst.is_known)
            or dst.tensile_min_mpa < src.tensile_min_mpa
            or dst.proof_load_mpa < src.proof_load_mpa
        )
        is_upgrade = src.is_known and dst.is_known and dst.tensile_min_mpa > src.tensile_min_mpa
        return GradeComparison(
            source_grade=src.grade_code,
            target_grade=dst.grade_code,
            tensile_delta_mpa=delta,
            is_downgrade=is_downgrade,
            is_upgrade=is_upgrade,
            cross_family=src.family != dst.family,
        )
