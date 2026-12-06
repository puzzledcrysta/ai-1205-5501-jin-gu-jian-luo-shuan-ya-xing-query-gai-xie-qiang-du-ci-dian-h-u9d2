from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class CandidateSkuSpec:
    sku_id: str
    spec_text: str
    thread_system: str
    diameter_mm: float
    pitch_mm: float
    grade_code: str
    coating: str
    recommended_torque_nm: float
    batch_id: str

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class BlockedCandidate:
    sku_id: str
    grade_code: str
    batch_id: str
    reason_codes: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["reason_codes"] = list(self.reason_codes)
        return payload


@dataclass(frozen=True)
class ComplianceVerdict:
    edition_id: int
    config_hash: str
    window_checked_utc: str
    approved_skus: tuple[CandidateSkuSpec, ...]
    blocked_candidates: tuple[BlockedCandidate, ...]
    all_reason_codes: tuple[str, ...]
    cache_hit: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "edition_id": self.edition_id,
            "config_hash": self.config_hash,
            "window_checked_utc": self.window_checked_utc,
            "approved_skus": [s.as_dict() for s in self.approved_skus],
            "blocked_candidates": [b.as_dict() for b in self.blocked_candidates],
            "all_reason_codes": list(self.all_reason_codes),
            "cache_hit": self.cache_hit,
        }
