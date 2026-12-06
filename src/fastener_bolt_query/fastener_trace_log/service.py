from __future__ import annotations

from pathlib import Path

from ..bolt_dict_deploy import BoltDictDeployService, DictionaryEdition
from ..core import CatalogVault
from ..fastener_syngraph.contracts import RewriteTreeResult
from ..tensile_block_gate.contracts import ComplianceVerdict
from ..torque_match_scorer.contracts import TorqueScoreCard
from .audit_journal import FastenerAuditJournal
from .contracts import AuditSummary, InterceptReceipt


class FastenerTraceLogService:
    """Public trace ledger service with edition-keyed summary cache invalidation."""

    def __init__(
        self,
        vault: CatalogVault,
        dict_service: BoltDictDeployService,
        snapshot_path: str | Path | None = None,
    ) -> None:
        self._dict_service = dict_service
        self._journal = FastenerAuditJournal(vault, snapshot_path=snapshot_path)
        self._summary_cache: dict[tuple[int, str], AuditSummary] = {}
        self.invalidation_events: int = 0
        self._dict_service.register_invalidation_hook("fastener_trace_log", self.on_edition_changed)

    def on_edition_changed(self, edition: DictionaryEdition) -> None:
        self._summary_cache.clear()
        self.invalidation_events += 1

    def cache_size(self) -> int:
        return len(self._summary_cache)

    def record_execution(
        self,
        query_text: str,
        rewrite_tree: RewriteTreeResult,
        verdict: ComplianceVerdict,
        score_card: TorqueScoreCard,
    ) -> InterceptReceipt:
        edition = self._dict_service.active_edition()
        self._summary_cache.clear()
        return self._journal.record(
            query_text=query_text,
            edition=edition,
            rewrite_tree=rewrite_tree,
            verdict=verdict,
            score_card=score_card,
        )

    def recent_receipts(self, limit: int = 20) -> list[InterceptReceipt]:
        return self._journal.fetch_recent(limit=limit)

    def edition_summary(self) -> AuditSummary:
        edition = self._dict_service.active_edition()
        key = (edition.edition_id, edition.config_hash)
        cached = self._summary_cache.get(key)
        if cached is not None:
            return AuditSummary(
                edition_id=cached.edition_id,
                config_hash=cached.config_hash,
                total_queries=cached.total_queries,
                blocked_queries=cached.blocked_queries,
                ood_queries=cached.ood_queries,
                cache_hit=True,
                reason_histogram=dict(cached.reason_histogram),
            )
        self._summary_cache.clear()
        fresh = self._journal.build_summary(edition, cache_hit=False)
        self._summary_cache[key] = fresh
        return fresh
