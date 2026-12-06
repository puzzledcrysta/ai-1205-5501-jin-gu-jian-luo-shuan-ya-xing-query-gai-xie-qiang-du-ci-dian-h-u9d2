from __future__ import annotations

from datetime import datetime, timezone

from ..bolt_dict_deploy.contracts import DictionaryEdition, RecallWindowRule
from ..bolt_grade_norm import BoltGradeNormService
from .contracts import BlockedCandidate, CandidateSkuSpec, ComplianceVerdict


def parse_utc_timestamp(ts: str) -> datetime:
    normalized = ts.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    dt = datetime.fromisoformat(normalized)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def in_half_open_utc_window(check_utc: datetime, start_utc: datetime, end_utc: datetime) -> bool:
    """Evaluate half-open interval [start_utc, end_utc) for deterministic boundary handling."""
    return start_utc <= check_utc < end_utc


class TensileComplianceGuard:
    """Deterministic compliance filter blocking low-strength, hydrogen-risk, and recalled bolts."""

    def __init__(self, grade_service: BoltGradeNormService) -> None:
        self._grade_service = grade_service

    def build_recall_index(
        self, edition: DictionaryEdition
    ) -> dict[str, list[tuple[datetime, datetime, str]]]:
        index: dict[str, list[tuple[datetime, datetime, str]]] = {}
        for rule in edition.recall_windows:
            start_dt = parse_utc_timestamp(rule.effective_from_utc)
            end_dt = parse_utc_timestamp(rule.retired_at_utc)
            index.setdefault(rule.batch_id, []).append((start_dt, end_dt, rule.reason))
        return index

    def evaluate(
        self,
        edition: DictionaryEdition,
        recall_index: dict[str, list[tuple[datetime, datetime, str]]],
        candidates: list[CandidateSkuSpec],
        required_grade: str | None,
        required_thread_system: str | None,
        check_time_utc: str,
        cache_hit: bool,
    ) -> ComplianceVerdict:
        check_dt = parse_utc_timestamp(check_time_utc)
        approved: list[CandidateSkuSpec] = []
        blocked: list[BlockedCandidate] = []
        reason_union: set[str] = set()

        for sku in candidates:
            reasons: list[str] = []

            # 1. Half-open UTC batch recall window [effective_from_utc, retired_at_utc)
            for start_dt, end_dt, recall_reason in recall_index.get(sku.batch_id, ()):
                if in_half_open_utc_window(check_dt, start_dt, end_dt):
                    reasons.append(recall_reason)

            # 2. Edition-wide minimum tensile floor
            floor_cmp = self._grade_service.compare_strength(edition.min_allowed_grade, sku.grade_code)
            if floor_cmp.is_downgrade:
                reasons.append("BELOW_EDITION_MIN_TENSILE_FLOOR")

            # 3. Query-requested strength floor (prevent low-strength substitution)
            if required_grade:
                req_cmp = self._grade_service.compare_strength(required_grade, sku.grade_code)
                if req_cmp.is_downgrade:
                    reasons.append("TENSILE_DOWNGRADE_FORBIDDEN")

            # 4. Metric vs Imperial system guard
            if (
                not edition.allow_metric_imperial_cross
                and required_thread_system in {"METRIC", "IMPERIAL"}
                and sku.thread_system != required_thread_system
            ):
                reasons.append("THREAD_SYSTEM_CROSS_MISMATCH")

            # 5. Hydrogen embrittlement guard for >=12.9 electroplated zinc coatings
            norm_grade = self._grade_service.normalize_grade(sku.grade_code)
            if (
                edition.block_zinc_12_9_hydrogen_risk
                and norm_grade.grade_code == "12.9"
                and sku.coating in {"electro_zinc", "zinc_plated"}
            ):
                reasons.append("HYDROGEN_EMBRITTLEMENT_12_9_ZINC")

            if reasons:
                unique_reasons = tuple(sorted(set(reasons)))
                reason_union.update(unique_reasons)
                blocked.append(
                    BlockedCandidate(
                        sku_id=sku.sku_id,
                        grade_code=sku.grade_code,
                        batch_id=sku.batch_id,
                        reason_codes=unique_reasons,
                    )
                )
            else:
                approved.append(sku)

        return ComplianceVerdict(
            edition_id=edition.edition_id,
            config_hash=edition.config_hash,
            window_checked_utc=check_time_utc,
            approved_skus=tuple(approved),
            blocked_candidates=tuple(blocked),
            all_reason_codes=tuple(sorted(reason_union)),
            cache_hit=cache_hit,
        )
