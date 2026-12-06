from __future__ import annotations

from pathlib import Path

from ..bolt_dict_deploy import BoltDictDeployService, DictionaryEdition
from ..core import CatalogVault
from ..fastener_syngraph.contracts import RewriteTreeResult
from ..tensile_block_gate.contracts import ComplianceVerdict
from ..torque_match_scorer.contracts import TorqueScoreCard
from .audit_journal import FastenerAuditJournal
from .contracts import (
    AuditSummary,
    InterceptReceipt,
    RecallDisposition,
    RecallReconciliationReport,
)
from .reconciliation import RecallDispositionEngine


class FastenerTraceLogService:
    """Public trace ledger service with edition-keyed summary cache invalidation.

    Late recall linkage: every deploy or rollback broadcasts the new edition through
    the shared invalidation hook, at which point historical receipts whose released
    candidates fall inside a recall window receive a separate invalidation basis. The
    original receipt rows are never rewritten, so audit fidelity is preserved while
    the effective release conclusion becomes ``DO_NOT_RELEASE`` for hit receipts.
    """

    def __init__(
        self,
        vault: CatalogVault,
        dict_service: BoltDictDeployService,
        snapshot_path: str | Path | None = None,
    ) -> None:
        self._dict_service = dict_service
        self._vault = vault
        self._journal = FastenerAuditJournal(vault, snapshot_path=snapshot_path)
        self._reconciliation = RecallDispositionEngine()
        self._summary_cache: dict[tuple[int, str], AuditSummary] = {}
        self.invalidation_events: int = 0
        self.last_reconciliation: RecallReconciliationReport | None = None
        self._pending_reconciliation: RecallReconciliationReport | None = None
        self._dict_service.register_invalidation_hook("fastener_trace_log", self.on_edition_changed)

    def on_edition_changed(self, edition: DictionaryEdition) -> None:
        self._summary_cache.clear()
        self.invalidation_events += 1
        # Late recall records arriving with this edition are reconciled against
        # every historical receipt, appending disposition bases without touching originals.
        self.last_reconciliation = self._reconciliation.reconcile(self._vault, edition)
        self._pending_reconciliation = self.last_reconciliation
        if self.last_reconciliation.dispositions_created:
            if self._journal.snapshot_path:
                self._journal.export_snapshot(self._journal.snapshot_path)
            # Any new disposition changes the effective summary counts.
            self._summary_cache.clear()

    def drain_reconciliation_report(self) -> RecallReconciliationReport | None:
        report = self._pending_reconciliation
        self._pending_reconciliation = None
        return report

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
        stored = self._journal.record(
            query_text=query_text,
            edition=edition,
            rewrite_tree=rewrite_tree,
            verdict=verdict,
            score_card=score_card,
        )
        # A later reconciliation may already apply to this receipt's candidates;
        # present the effective release state without mutating the stored row.
        return self._journal.fetch_receipt(stored.receipt_id) or stored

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
                invalidated_queries=cached.invalidated_queries,
            )
        self._summary_cache.clear()
        fresh = self._journal.build_summary(edition, cache_hit=False)
        self._summary_cache[key] = fresh
        return fresh

    def reconcile_late_recalls(self, edition: DictionaryEdition | None = None) -> RecallReconciliationReport:
        """Apply the active edition's recall windows to historical receipts.

        Re-submitting the same batch (追补重试) is idempotent: the underlying
        disposition table is unique on ``(receipt_id, batch_id)``.
        """
        target = edition if edition is not None else self._dict_service.active_edition()
        report = self._reconciliation.reconcile(self._vault, target)
        self.last_reconciliation = report
        self._summary_cache.clear()
        if self._journal.snapshot_path:
            self._journal.export_snapshot(self._journal.snapshot_path)
        return report

    def recall_dispositions(self, receipt_id: str) -> list[RecallDisposition]:
        return self._reconciliation.dispositions_for(self._vault, receipt_id)

    def receipt_disposition_view(self, receipt_id: str) -> dict[str, object] | None:
        """Return the release conclusion for a receipt with its invalidation bases."""
        receipt = self._journal.fetch_receipt(receipt_id)
        if receipt is None:
            return None
        return {
            "receipt": receipt.as_dict(),
            "dispositions": [d.as_dict() for d in self.recall_dispositions(receipt_id)],
        }
