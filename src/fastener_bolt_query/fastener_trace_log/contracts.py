from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class InterceptReceipt:
    receipt_id: str
    query_text: str
    edition_id: int
    config_hash: str
    allowed: bool
    reason_codes: tuple[str, ...]
    top_sku_id: str | None
    is_ood: bool
    rewrite_branches_count: int
    blocked_skus_count: int
    recorded_at_utc: str
    payload: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["reason_codes"] = list(self.reason_codes)
        return data


@dataclass(frozen=True)
class AuditSummary:
    edition_id: int
    config_hash: str
    total_queries: int
    blocked_queries: int
    ood_queries: int
    cache_hit: bool
    reason_histogram: dict[str, int]

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)
