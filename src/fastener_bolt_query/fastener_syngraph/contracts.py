from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class RewriteBranch:
    source_term: str
    target_term: str
    target_grade: str
    hop_count: int
    cumulative_cost: float
    path_nodes: tuple[str, ...]
    is_upgrade: bool

    def as_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["path_nodes"] = list(self.path_nodes)
        return payload


@dataclass(frozen=True)
class RewriteTreeResult:
    edition_id: int
    config_hash: str
    seed_term: str
    source_grade: str
    branches: tuple[RewriteBranch, ...]
    blocked_downgrades: tuple[dict[str, str], ...]
    broken_cycles: tuple[tuple[str, ...], ...]
    cache_hit: bool
    beam_truncated: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "edition_id": self.edition_id,
            "config_hash": self.config_hash,
            "seed_term": self.seed_term,
            "source_grade": self.source_grade,
            "branches": [b.as_dict() for b in self.branches],
            "blocked_downgrades": list(self.blocked_downgrades),
            "broken_cycles": [list(c) for c in self.broken_cycles],
            "cache_hit": self.cache_hit,
            "beam_truncated": self.beam_truncated,
        }
