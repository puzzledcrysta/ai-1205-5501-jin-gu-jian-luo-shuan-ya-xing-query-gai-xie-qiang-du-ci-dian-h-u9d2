from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum
from typing import Any


class StrengthFamily(str, Enum):
    ISO_CARBON = "ISO_898_1_CARBON"
    ISO_STAINLESS = "ISO_3506_STAINLESS"
    ASTM_STRUCTURAL = "ASTM_STRUCTURAL"
    SAE_IMPERIAL = "SAE_J429"
    UNKNOWN = "UNKNOWN"


class PitchSeries(str, Enum):
    COARSE = "COARSE"
    FINE = "FINE"
    EXTRA_FINE = "EXTRA_FINE"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class NormalizedBoltGrade:
    grade_code: str
    family: StrengthFamily
    tensile_min_mpa: int
    yield_mpa: int
    proof_load_mpa: int
    strength_tier: int
    pitch_series: PitchSeries
    hydrogen_sensitive: bool
    is_known: bool = True

    def as_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["family"] = self.family.value
        payload["pitch_series"] = self.pitch_series.value
        return payload


@dataclass(frozen=True)
class GradeComparison:
    source_grade: str
    target_grade: str
    tensile_delta_mpa: int
    is_downgrade: bool
    is_upgrade: bool
    cross_family: bool

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)
