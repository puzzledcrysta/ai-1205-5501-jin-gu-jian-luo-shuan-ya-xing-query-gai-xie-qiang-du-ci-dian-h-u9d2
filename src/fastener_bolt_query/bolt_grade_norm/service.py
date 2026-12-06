from __future__ import annotations

from .contracts import GradeComparison, NormalizedBoltGrade
from .grade_mapper import GRADE_SPECS, BoltGradeCanonicalizer


class BoltGradeNormService:
    """Public service for normalizing fastener strength grades and pitch series."""

    def __init__(self) -> None:
        self._mapper = BoltGradeCanonicalizer()

    def normalize_grade(
        self,
        raw_grade: str,
        diameter_mm: float | None = None,
        pitch_mm: float | None = None,
        imperial_series: str | None = None,
    ) -> NormalizedBoltGrade:
        return self._mapper.normalize(
            raw_grade=raw_grade,
            diameter_mm=diameter_mm,
            pitch_mm=pitch_mm,
            imperial_series=imperial_series,
        )

    def compare_strength(self, source_grade: str, target_grade: str) -> GradeComparison:
        return self._mapper.compare(source_grade, target_grade)

    def list_supported_grades(self) -> list[str]:
        return sorted(GRADE_SPECS.keys(), key=lambda g: (int(GRADE_SPECS[g]["tier"]), g))
