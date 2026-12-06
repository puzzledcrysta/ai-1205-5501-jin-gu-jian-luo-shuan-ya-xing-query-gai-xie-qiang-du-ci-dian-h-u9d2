from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..bolt_dict_deploy.contracts import DictionaryEdition
from ..core import CatalogVault, atomic_write_json
from ..fastener_syngraph.contracts import RewriteTreeResult
from ..tensile_block_gate.contracts import ComplianceVerdict
from ..torque_match_scorer.contracts import TorqueScoreCard
from .contracts import (
    AuditSummary,
    InterceptReceipt,
    RELEASE_CONCLUSION_DO_NOT_RELEASE,
    RELEASE_CONCLUSION_RELEASE,
)
from .reconciliation import (
    RecallDispositionEngine,
    effective_release_state,
    invalidation_reason_codes,
    is_releasable,
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class FastenerAuditJournal:
    """Persists rewrite/interception receipts into SQLite WAL and atomic JSON snapshots."""

    def __init__(self, vault: CatalogVault, snapshot_path: str | Path | None = None) -> None:
        self.vault = vault
        self.snapshot_path = Path(snapshot_path) if snapshot_path else None
        self._reconciliation = RecallDispositionEngine()

    def record(
        self,
        query_text: str,
        edition: DictionaryEdition,
        rewrite_tree: RewriteTreeResult,
        verdict: ComplianceVerdict,
        score_card: TorqueScoreCard,
    ) -> InterceptReceipt:
        receipt_id = f"BOLT-RCP-{uuid.uuid4().hex[:12].upper()}"
        reason_codes = set(verdict.all_reason_codes)
        if rewrite_tree.blocked_downgrades:
            reason_codes.add("TENSILE_DOWNGRADE_FORBIDDEN")
        if score_card.is_ood and score_card.ood_reason:
            reason_codes.add(score_card.ood_reason)

        top_sku = score_card.scored_candidates[0].sku_id if score_card.scored_candidates and not score_card.is_ood else None
        allowed = (not score_card.is_ood) and bool(verdict.approved_skus)
        recorded_at = _utc_now()
        payload = {
            "rewrite_tree": rewrite_tree.as_dict(),
            "verdict": verdict.as_dict(),
            "score_card": score_card.as_dict(),
        }
        sorted_reasons = tuple(sorted(reason_codes))
        receipt = InterceptReceipt(
            receipt_id=receipt_id,
            query_text=query_text,
            edition_id=edition.edition_id,
            config_hash=edition.config_hash,
            allowed=allowed,
            reason_codes=sorted_reasons,
            top_sku_id=top_sku,
            is_ood=score_card.is_ood,
            rewrite_branches_count=len(rewrite_tree.branches),
            blocked_skus_count=len(verdict.blocked_candidates),
            recorded_at_utc=recorded_at,
            payload=payload,
            effective_release_conclusion=(
                RELEASE_CONCLUSION_RELEASE if allowed else RELEASE_CONCLUSION_DO_NOT_RELEASE
            ),
            releasable=allowed,
        )

        with self.vault.write_tx() as conn:
            conn.execute(
                """
                INSERT INTO fastener_trace_entries (
                    receipt_id, query_text, edition_id, config_hash, allowed,
                    reason_codes_json, payload_json, recorded_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    receipt.receipt_id,
                    receipt.query_text,
                    receipt.edition_id,
                    receipt.config_hash,
                    1 if receipt.allowed else 0,
                    json.dumps(list(receipt.reason_codes), ensure_ascii=False),
                    json.dumps(receipt.payload, ensure_ascii=False),
                    receipt.recorded_at_utc,
                ),
            )
        if self.snapshot_path:
            self.export_snapshot(self.snapshot_path)
        return receipt

    def fetch_recent(self, limit: int = 20) -> list[InterceptReceipt]:
        with self.vault.read_conn() as conn:
            rows = conn.execute(
                "SELECT * FROM fastener_trace_entries ORDER BY rowid DESC LIMIT ?",
                (max(1, limit),),
            ).fetchall()
        return self._rows_to_receipts(rows)

    def fetch_receipt(self, receipt_id: str) -> InterceptReceipt | None:
        with self.vault.read_conn() as conn:
            rows = conn.execute(
                "SELECT * FROM fastener_trace_entries WHERE receipt_id = ?",
                (receipt_id,),
            ).fetchall()
        receipts = self._rows_to_receipts(rows)
        return receipts[0] if receipts else None

    def _rows_to_receipts(self, rows: list[Any]) -> list[InterceptReceipt]:
        receipt_ids = [str(row["receipt_id"]) for row in rows]
        dispositions = self._reconciliation.dispositions_by_receipt(self.vault, receipt_ids)
        results: list[InterceptReceipt] = []
        for row in rows:
            payload = json.loads(row["payload_json"])
            reasons = tuple(json.loads(row["reason_codes_json"]))
            score_card = payload.get("score_card", {})
            scored = score_card.get("scored_candidates", [])
            is_ood = bool(score_card.get("is_ood", False))
            top_sku = scored[0]["sku_id"] if scored and not is_ood else None
            original_allowed = bool(row["allowed"])
            (
                conclusion,
                invalidated,
                invalidated_at,
                retained,
                revoked,
                carryover,
            ) = effective_release_state(original_allowed, dispositions.get(str(row["receipt_id"]), []))
            releasable = is_releasable(original_allowed, invalidated, conclusion, carryover)
            invalidation_reasons = invalidation_reason_codes(dispositions.get(str(row["receipt_id"]), []))
            results.append(
                InterceptReceipt(
                    receipt_id=str(row["receipt_id"]),
                    query_text=str(row["query_text"]),
                    edition_id=int(row["edition_id"]),
                    config_hash=str(row["config_hash"]),
                    allowed=original_allowed,
                    reason_codes=reasons,
                    top_sku_id=top_sku,
                    is_ood=is_ood,
                    rewrite_branches_count=len(payload.get("rewrite_tree", {}).get("branches", [])),
                    blocked_skus_count=len(payload.get("verdict", {}).get("blocked_candidates", [])),
                    recorded_at_utc=str(row["recorded_at_utc"]),
                    payload=payload,
                    invalidated=invalidated,
                    invalidated_at_utc=invalidated_at,
                    effective_release_conclusion=conclusion,
                    releasable=releasable,
                    invalidation_reason_codes=invalidation_reasons,
                    retained_sku_ids=retained,
                    revoked_sku_ids=revoked,
                    unmatched_candidates_carryover_allowed=carryover,
                )
            )
        return results

    def build_summary(self, edition: DictionaryEdition, cache_hit: bool) -> AuditSummary:
        with self.vault.read_conn() as conn:
            rows = conn.execute(
                """
                SELECT receipt_id, allowed, reason_codes_json, payload_json
                FROM fastener_trace_entries
                WHERE edition_id = ? AND config_hash = ?
                """,
                (edition.edition_id, edition.config_hash),
            ).fetchall()
            invalidated_ids = {
                str(row["receipt_id"])
                for row in conn.execute(
                    "SELECT DISTINCT receipt_id FROM fastener_recall_dispositions"
                ).fetchall()
            }

        total = len(rows)
        blocked_count = 0
        ood_count = 0
        invalidated_count = 0
        histogram: dict[str, int] = {}
        for row in rows:
            if not bool(row["allowed"]):
                blocked_count += 1
            if str(row["receipt_id"]) in invalidated_ids:
                invalidated_count += 1
            reasons = json.loads(row["reason_codes_json"])
            for r in reasons:
                histogram[r] = histogram.get(r, 0) + 1
            sc = json.loads(row["payload_json"]).get("score_card", {})
            if sc.get("is_ood"):
                ood_count += 1

        return AuditSummary(
            edition_id=edition.edition_id,
            config_hash=edition.config_hash,
            total_queries=total,
            blocked_queries=blocked_count,
            ood_queries=ood_count,
            cache_hit=cache_hit,
            reason_histogram=histogram,
            invalidated_queries=invalidated_count,
        )

    def export_snapshot(self, path: str | Path) -> Path:
        recent = [item.as_dict() for item in self.fetch_recent(limit=50)]
        return atomic_write_json(path, {"recent_receipts": recent, "exported_at_utc": _utc_now()})
