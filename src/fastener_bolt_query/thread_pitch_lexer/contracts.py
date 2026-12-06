from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class ThreadTokenKind(str, Enum):
    METRIC_SPEC = "METRIC_SPEC"
    IMPERIAL_SPEC = "IMPERIAL_SPEC"
    GRADE_TOKEN = "GRADE_TOKEN"
    COATING_TERM = "COATING_TERM"
    HEAD_STYLE = "HEAD_STYLE"
    PITCH_QUALIFIER = "PITCH_QUALIFIER"
    INTENT_TERM = "INTENT_TERM"


@dataclass(frozen=True)
class BoltTokenSpan:
    raw_text: str
    normalized_token: str
    kind: ThreadTokenKind
    char_start: int
    char_end: int
    byte_start: int
    byte_end: int
    metadata: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["kind"] = self.kind.value
        return payload


@dataclass(frozen=True)
class LexedBoltQuery:
    original_query: str
    normalized_query: str
    spans: tuple[BoltTokenSpan, ...]
    thread_system: str
    primary_diameter_mm: float | None
    primary_pitch_mm: float | None
    detected_grades: tuple[str, ...]
    detected_coatings: tuple[str, ...]
    zero_width_stripped: int
    fullwidth_folded: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "original_query": self.original_query,
            "normalized_query": self.normalized_query,
            "spans": [span.as_dict() for span in self.spans],
            "thread_system": self.thread_system,
            "primary_diameter_mm": self.primary_diameter_mm,
            "primary_pitch_mm": self.primary_pitch_mm,
            "detected_grades": list(self.detected_grades),
            "detected_coatings": list(self.detected_coatings),
            "zero_width_stripped": self.zero_width_stripped,
            "fullwidth_folded": self.fullwidth_folded,
        }
