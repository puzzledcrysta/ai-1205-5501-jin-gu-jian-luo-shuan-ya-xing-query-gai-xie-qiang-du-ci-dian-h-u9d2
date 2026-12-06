from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

RELEASE_CONCLUSION_RELEASE = "RELEASE"
RELEASE_CONCLUSION_DO_NOT_RELEASE = "DO_NOT_RELEASE"
DISPOSITION_HIT_CANDIDATES_REVOKED = "HIT_CANDIDATES_REVOKED"


@dataclass(frozen=True)
class RecallDisposition:
    """Separate invalidation basis recorded when a late recall hits an old receipt.

    The original receipt row is never mutated (``原件保持原样``); this record is the
    appended audit basis that revokes its release conclusion for recalled candidates.
    """

    disposition_id: int
    receipt_id: str
    batch_id: str
    recall_reason: str
    recall_fingerprint: str
    edition_id: int
    config_hash: str
    recall_effective_from_utc: str
    recall_retired_at_utc: str
    revoked_sku_ids: tuple[str, ...]
    retained_sku_ids: tuple[str, ...]
    release_conclusion: str
    unmatched_candidates_carryover_allowed: bool
    invalidated_at_utc: str

    def as_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["revoked_sku_ids"] = list(self.revoked_sku_ids)
        data["retained_sku_ids"] = list(self.retained_sku_ids)
        return data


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
    # Effective release state derived from separate recall dispositions. The
    # original ``allowed`` value above stays untouched for audit fidelity.
    invalidated: bool = False
    invalidated_at_utc: str | None = None
    effective_release_conclusion: str = RELEASE_CONCLUSION_RELEASE
    # Convenience flag: True only when the receipt released candidates and has
    # no invalidation basis. Consumers must gate on this instead of ``allowed``.
    releasable: bool = False
    invalidation_reason_codes: tuple[str, ...] = ()
    retained_sku_ids: tuple[str, ...] = ()
    revoked_sku_ids: tuple[str, ...] = ()
    unmatched_candidates_carryover_allowed: bool = False

    def as_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["reason_codes"] = list(self.reason_codes)
        data["invalidation_reason_codes"] = list(self.invalidation_reason_codes)
        data["retained_sku_ids"] = list(self.retained_sku_ids)
        data["revoked_sku_ids"] = list(self.revoked_sku_ids)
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
    invalidated_queries: int = 0

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class RecallReconciliationReport:
    """Per-deploy disposition result linking late recall records to old receipts."""

    edition_id: int
    config_hash: str
    receipts_scanned: int
    receipts_invalidated: int
    dispositions_created: int
    duplicates_suppressed: int
    recalled_batch_ids: tuple[str, ...]
    revoked_sku_ids: tuple[str, ...]
    retained_sku_ids: tuple[str, ...]
    unmatched_candidates_carryover_allowed: bool
    dispositions: tuple[RecallDisposition, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict[str, Any]:
        return {
            "edition_id": self.edition_id,
            "config_hash": self.config_hash,
            "receipts_scanned": self.receipts_scanned,
            "receipts_invalidated": self.receipts_invalidated,
            "dispositions_created": self.dispositions_created,
            "duplicates_suppressed": self.duplicates_suppressed,
            "recalled_batch_ids": list(self.recalled_batch_ids),
            "revoked_sku_ids": list(self.revoked_sku_ids),
            "retained_sku_ids": list(self.retained_sku_ids),
            "unmatched_candidates_carryover_allowed": self.unmatched_candidates_carryover_allowed,
            "dispositions": [d.as_dict() for d in self.dispositions],
        }
