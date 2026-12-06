from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Any

from ..bolt_dict_deploy import DictionaryEdition, RecallWindowRule
from ..core import CatalogVault, canonical_sha256
from .contracts import (
    DISPOSITION_HIT_CANDIDATES_REVOKED,
    RELEASE_CONCLUSION_DO_NOT_RELEASE,
    RELEASE_CONCLUSION_RELEASE,
    RecallDisposition,
    RecallReconciliationReport,
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_utc(ts: str) -> datetime:
    normalized = ts.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    dt = datetime.fromisoformat(normalized)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _in_half_open_window(check: datetime, start: datetime, end: datetime) -> bool:
    return start <= check < end


def _approved_candidates(payload: dict[str, Any]) -> list[dict[str, str]]:
    """Collect only candidates that were actually released; revoked basis applies to them."""
    verdict = payload.get("verdict") or {}
    items: list[dict[str, str]] = []
    for item in verdict.get("approved_skus") or []:
        if not isinstance(item, dict):
            continue
        sku_id = str(item.get("sku_id", "")).strip()
        batch_id = str(item.get("batch_id", "")).strip()
        if sku_id:
            items.append({"sku_id": sku_id, "batch_id": batch_id})
    return items


class RecallDispositionEngine:
    """Appends separate invalidation bases when late recall records hit old receipts.

    Invariants enforced here:
    - Original ``fastener_trace_entries`` rows are never mutated.
    - A disposition is unique per ``(receipt_id, batch_id)`` so re-submitting the
      same recall batch (追补重试) never revokes twice.
    - Dispositions are append-only and independent of the active edition, so a
      rollback can never resurrect an already invalidated receipt.
    """

    def reconcile(self, vault: CatalogVault, edition: DictionaryEdition) -> RecallReconciliationReport:
        rules: list[RecallWindowRule] = list(edition.recall_windows)
        if not rules:
            return RecallReconciliationReport(
                edition_id=edition.edition_id,
                config_hash=edition.config_hash,
                receipts_scanned=0,
                receipts_invalidated=0,
                dispositions_created=0,
                duplicates_suppressed=0,
                recalled_batch_ids=(),
                revoked_sku_ids=(),
                retained_sku_ids=(),
                unmatched_candidates_carryover_allowed=False,
            )

        parsed_rules: list[tuple[RecallWindowRule, datetime, datetime]] = []
        for rule in rules:
            parsed_rules.append((rule, _parse_utc(rule.effective_from_utc), _parse_utc(rule.retired_at_utc)))

        now = _utc_now()
        created: list[RecallDisposition] = []
        duplicates = 0
        invalidated_receipts = 0
        revoked_all: set[str] = set()
        retained_all: set[str] = set()
        carryover_any = False

        with vault.read_conn() as conn:
            rows = conn.execute(
                """
                SELECT receipt_id, allowed, payload_json, recorded_at_utc
                FROM fastener_trace_entries
                ORDER BY rowid ASC
                """
            ).fetchall()
            existing = {
                (str(row["receipt_id"]), str(row["batch_id"]))
                for row in conn.execute(
                    "SELECT receipt_id, batch_id FROM fastener_recall_dispositions"
                ).fetchall()
            }

        for row in rows:
            # Only receipts that actually released candidates need an invalidation
            # basis; a receipt that was already held back cannot keep releasing.
            if int(row["allowed"]) != 1:
                continue
            try:
                payload = json.loads(row["payload_json"])
                recorded_at = _parse_utc(str(row["recorded_at_utc"]))
            except (ValueError, TypeError, json.JSONDecodeError):
                continue

            candidates = _approved_candidates(payload)
            if not candidates:
                continue

            created_before = len(created)

            hits: dict[str, list[str]] = {}
            for rule, start, end in parsed_rules:
                if not _in_half_open_window(recorded_at, start, end):
                    continue
                hit_skus = [
                    c["sku_id"] for c in candidates
                    if c["batch_id"] == rule.batch_id
                ]
                if hit_skus:
                    hits.setdefault(rule.batch_id, []).extend(hit_skus)

            if not hits:
                continue

            hit_sku_ids = {sku for skus in hits.values() for sku in skus}
            retained_sku_ids = sorted({c["sku_id"] for c in candidates} - hit_sku_ids)
            carryover_allowed = bool(retained_sku_ids)

            receipt_id = str(row["receipt_id"])
            for batch_id, skus in sorted(hits.items()):
                rule = next(r for r, _, _ in parsed_rules if r.batch_id == batch_id)
                revoked_sku_ids = tuple(sorted(set(skus)))
                if (receipt_id, batch_id) in existing:
                    # Re-submitting the same recall batch (追补重试) is idempotent;
                    # the earlier disposition already revokes these candidates.
                    duplicates += 1
                    continue

                fingerprint = canonical_sha256(
                    {
                        "batch_id": batch_id,
                        "reason": rule.reason,
                        "effective_from_utc": rule.effective_from_utc,
                        "retired_at_utc": rule.retired_at_utc,
                    }
                )
                disposition = RecallDisposition(
                    disposition_id=0,
                    receipt_id=receipt_id,
                    batch_id=batch_id,
                    recall_reason=rule.reason,
                    recall_fingerprint=fingerprint,
                    edition_id=edition.edition_id,
                    config_hash=edition.config_hash,
                    recall_effective_from_utc=rule.effective_from_utc,
                    recall_retired_at_utc=rule.retired_at_utc,
                    revoked_sku_ids=revoked_sku_ids,
                    retained_sku_ids=tuple(retained_sku_ids),
                    release_conclusion=RELEASE_CONCLUSION_DO_NOT_RELEASE,
                    unmatched_candidates_carryover_allowed=carryover_allowed,
                    invalidated_at_utc=now,
                )

                with vault.write_tx() as conn:
                    try:
                        cur = conn.execute(
                            """
                            INSERT INTO fastener_recall_dispositions (
                                receipt_id, batch_id, recall_reason, recall_fingerprint,
                                edition_id, config_hash, recall_effective_from_utc,
                                recall_retired_at_utc, revoked_sku_ids_json,
                                retained_sku_ids_json, release_conclusion,
                                carryover_allowed, invalidated_at_utc
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                disposition.receipt_id,
                                disposition.batch_id,
                                disposition.recall_reason,
                                disposition.recall_fingerprint,
                                disposition.edition_id,
                                disposition.config_hash,
                                disposition.recall_effective_from_utc,
                                disposition.recall_retired_at_utc,
                                json.dumps(list(revoked_sku_ids), ensure_ascii=False),
                                json.dumps(retained_sku_ids, ensure_ascii=False),
                                disposition.release_conclusion,
                                1 if carryover_allowed else 0,
                                disposition.invalidated_at_utc,
                            ),
                        )
                    except sqlite3.IntegrityError:
                        # Concurrent retry won the unique (receipt_id, batch_id) race;
                        # the existing disposition already revokes these candidates.
                        duplicates += 1
                        existing.add((receipt_id, batch_id))
                        continue
                    disposition = RecallDisposition(
                        disposition_id=int(cur.lastrowid),
                        receipt_id=disposition.receipt_id,
                        batch_id=disposition.batch_id,
                        recall_reason=disposition.recall_reason,
                        recall_fingerprint=disposition.recall_fingerprint,
                        edition_id=disposition.edition_id,
                        config_hash=disposition.config_hash,
                        recall_effective_from_utc=disposition.recall_effective_from_utc,
                        recall_retired_at_utc=disposition.recall_retired_at_utc,
                        revoked_sku_ids=disposition.revoked_sku_ids,
                        retained_sku_ids=disposition.retained_sku_ids,
                        release_conclusion=disposition.release_conclusion,
                        unmatched_candidates_carryover_allowed=disposition.unmatched_candidates_carryover_allowed,
                        invalidated_at_utc=disposition.invalidated_at_utc,
                    )
                existing.add((receipt_id, batch_id))
                created.append(disposition)
                revoked_all.update(revoked_sku_ids)
                retained_all.update(retained_sku_ids)
                carryover_any = carryover_any or carryover_allowed

            if len(created) > created_before:
                invalidated_receipts += 1

        return RecallReconciliationReport(
            edition_id=edition.edition_id,
            config_hash=edition.config_hash,
            receipts_scanned=len(rows),
            receipts_invalidated=invalidated_receipts,
            dispositions_created=len(created),
            duplicates_suppressed=duplicates,
            recalled_batch_ids=tuple(sorted({r.batch_id for r in rules})),
            revoked_sku_ids=tuple(sorted(revoked_all)),
            retained_sku_ids=tuple(sorted(retained_all)),
            unmatched_candidates_carryover_allowed=carryover_any,
            dispositions=tuple(created),
        )

    def dispositions_for(self, vault: CatalogVault, receipt_id: str) -> list[RecallDisposition]:
        with vault.read_conn() as conn:
            rows = conn.execute(
                """
                SELECT * FROM fastener_recall_dispositions
                WHERE receipt_id = ?
                ORDER BY disposition_id ASC
                """,
                (receipt_id,),
            ).fetchall()
        return [_row_to_disposition(row) for row in rows]

    def dispositions_by_receipt(self, vault: CatalogVault, receipt_ids: list[str]) -> dict[str, list[RecallDisposition]]:
        if not receipt_ids:
            return {}
        placeholders = ",".join("?" for _ in receipt_ids)
        with vault.read_conn() as conn:
            rows = conn.execute(
                f"""
                SELECT * FROM fastener_recall_dispositions
                WHERE receipt_id IN ({placeholders})
                ORDER BY disposition_id ASC
                """,
                receipt_ids,
            ).fetchall()
        grouped: dict[str, list[RecallDisposition]] = {}
        for row in rows:
            grouped.setdefault(str(row["receipt_id"]), []).append(_row_to_disposition(row))
        return grouped


def _row_to_disposition(row: Any) -> RecallDisposition:
    return RecallDisposition(
        disposition_id=int(row["disposition_id"]),
        receipt_id=str(row["receipt_id"]),
        batch_id=str(row["batch_id"]),
        recall_reason=str(row["recall_reason"]),
        recall_fingerprint=str(row["recall_fingerprint"]),
        edition_id=int(row["edition_id"]),
        config_hash=str(row["config_hash"]),
        recall_effective_from_utc=str(row["recall_effective_from_utc"]),
        recall_retired_at_utc=str(row["recall_retired_at_utc"]),
        revoked_sku_ids=tuple(json.loads(row["revoked_sku_ids_json"])),
        retained_sku_ids=tuple(json.loads(row["retained_sku_ids_json"])),
        release_conclusion=str(row["release_conclusion"]),
        unmatched_candidates_carryover_allowed=bool(row["carryover_allowed"]),
        invalidated_at_utc=str(row["invalidated_at_utc"]),
    )


def effective_release_state(
    allowed: bool, dispositions: list[RecallDisposition]
) -> tuple[str, bool, str | None, tuple[str, ...], tuple[str, ...], bool]:
    """Derive release conclusion without mutating the original receipt row."""
    if not dispositions:
        conclusion = RELEASE_CONCLUSION_RELEASE if allowed else RELEASE_CONCLUSION_DO_NOT_RELEASE
        return conclusion, False, None, (), (), False
    revoked = sorted({sku for d in dispositions for sku in d.revoked_sku_ids})
    retained = sorted({sku for d in dispositions for sku in d.retained_sku_ids})
    carryover = any(d.unmatched_candidates_carryover_allowed for d in dispositions)
    invalidated_at = max(d.invalidated_at_utc for d in dispositions)
    return RELEASE_CONCLUSION_DO_NOT_RELEASE, True, invalidated_at, tuple(retained), tuple(revoked), carryover


def invalidation_reason_codes(dispositions: list[RecallDisposition]) -> tuple[str, ...]:
    """Explicit reason codes proving why the historical release no longer holds."""
    if not dispositions:
        return ()
    reasons: set[str] = {DISPOSITION_HIT_CANDIDATES_REVOKED}
    for d in dispositions:
        reasons.add(d.recall_reason)
    return tuple(sorted(reasons))


def is_releasable(
    allowed: bool,
    invalidated: bool,
    effective_conclusion: str,
    carryover_allowed: bool,
) -> bool:
    """A hit receipt may not be released; carryover only covers unmatched candidates
    that must be re-evaluated, never the old credential itself."""
    return bool(allowed) and not invalidated and effective_conclusion == RELEASE_CONCLUSION_RELEASE


__all__ = [
    "DISPOSITION_HIT_CANDIDATES_REVOKED",
    "RecallDispositionEngine",
    "effective_release_state",
    "invalidation_reason_codes",
    "is_releasable",
]
