from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class ScoredBoltCandidate:
    sku_id: str
    spec_text: str
    grade_code: str
    raw_logit: float
    probability: float
    torque_delta_ratio: float
    matched_rewrite_branch: str | None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class TorqueScoreCard:
    scored_candidates: tuple[ScoredBoltCandidate, ...]
    probabilities: tuple[float, ...]
    free_energy: float
    is_ood: bool
    ood_reason: str | None
    temperature: float
    ood_cutoff: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "scored_candidates": [c.as_dict() for c in self.scored_candidates],
            "probabilities": list(self.probabilities),
            "free_energy": self.free_energy,
            "is_ood": self.is_ood,
            "ood_reason": self.ood_reason,
            "temperature": self.temperature,
            "ood_cutoff": self.ood_cutoff,
        }
