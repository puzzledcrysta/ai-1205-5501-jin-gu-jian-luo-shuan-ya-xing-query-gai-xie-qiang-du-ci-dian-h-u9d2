from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class SynonymEdgeSpec:
    src: str
    dst: str
    grade: str
    cost: float = 0.1

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class RecallWindowRule:
    batch_id: str
    reason: str
    effective_from_utc: str
    retired_at_utc: str

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class DictionaryEdition:
    edition_id: int
    edition_tag: str
    config_hash: str
    min_allowed_grade: str
    synonym_edges: tuple[SynonymEdgeSpec, ...] = field(default_factory=tuple)
    recall_windows: tuple[RecallWindowRule, ...] = field(default_factory=tuple)
    allow_metric_imperial_cross: bool = False
    block_zinc_12_9_hydrogen_risk: bool = True
    published_at_utc: str = ""
    is_active: bool = True

    def as_dict(self) -> dict[str, Any]:
        return {
            "edition_id": self.edition_id,
            "edition_tag": self.edition_tag,
            "config_hash": self.config_hash,
            "min_allowed_grade": self.min_allowed_grade,
            "synonym_edges": [edge.as_dict() for edge in self.synonym_edges],
            "recall_windows": [rule.as_dict() for rule in self.recall_windows],
            "allow_metric_imperial_cross": self.allow_metric_imperial_cross,
            "block_zinc_12_9_hydrogen_risk": self.block_zinc_12_9_hydrogen_risk,
            "published_at_utc": self.published_at_utc,
            "is_active": self.is_active,
        }


@dataclass(frozen=True)
class DeployResult:
    edition: DictionaryEdition
    previous_edition_id: int
    notified_consumers: tuple[str, ...]
    # Late recall disposition summary appended by consumers (e.g. fastener_trace_log).
    recall_reconciliation: dict[str, Any] | None = None
    recall_table_cleared: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "edition": self.edition.as_dict(),
            "previous_edition_id": self.previous_edition_id,
            "notified_consumers": list(self.notified_consumers),
            "recall_reconciliation": self.recall_reconciliation,
            "recall_table_cleared": self.recall_table_cleared,
        }
