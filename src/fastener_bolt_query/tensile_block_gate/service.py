from __future__ import annotations

from datetime import datetime

from ..bolt_dict_deploy import BoltDictDeployService, DictionaryEdition
from ..bolt_grade_norm import BoltGradeNormService
from .compliance_guard import TensileComplianceGuard
from .contracts import CandidateSkuSpec, ComplianceVerdict


class TensileBlockGateService:
    """Public compliance gate with edition-bound recall cache invalidation."""

    def __init__(
        self,
        dict_service: BoltDictDeployService,
        grade_service: BoltGradeNormService,
    ) -> None:
        self._dict_service = dict_service
        self._guard = TensileComplianceGuard(grade_service)
        self._recall_cache: dict[tuple[int, str], dict[str, list[tuple[datetime, datetime, str]]]] = {}
        self.invalidation_events: int = 0
        self._dict_service.register_invalidation_hook("tensile_block_gate", self.on_edition_changed)

    def on_edition_changed(self, edition: DictionaryEdition) -> None:
        self._recall_cache.clear()
        self.invalidation_events += 1

    def cache_size(self) -> int:
        return len(self._recall_cache)

    def screen_candidates(
        self,
        candidates: list[CandidateSkuSpec],
        required_grade: str | None,
        required_thread_system: str | None,
        check_time_utc: str,
    ) -> ComplianceVerdict:
        edition = self._dict_service.active_edition()
        cache_key = (edition.edition_id, edition.config_hash)
        recall_index = self._recall_cache.get(cache_key)
        cache_hit = recall_index is not None
        if recall_index is None:
            # Invalidate stale recall window cache when edition hash changes
            self._recall_cache.clear()
            recall_index = self._guard.build_recall_index(edition)
            self._recall_cache[cache_key] = recall_index

        return self._guard.evaluate(
            edition=edition,
            recall_index=recall_index,
            candidates=candidates,
            required_grade=required_grade,
            required_thread_system=required_thread_system,
            check_time_utc=check_time_utc,
            cache_hit=cache_hit,
        )
