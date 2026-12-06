from __future__ import annotations

from ..bolt_dict_deploy import BoltDictDeployService, DictionaryEdition
from ..bolt_grade_norm import BoltGradeNormService
from .contracts import RewriteTreeResult
from .rewrite_graph import CompiledSynGraph, FastenerRewriteGraphEngine


class FastenerSyngraphService:
    """Public service for cycle-free bounded rewrite tree expansion with hash-keyed cache."""

    def __init__(
        self,
        dict_service: BoltDictDeployService,
        grade_service: BoltGradeNormService,
        beam_width: int = 4,
        max_hops: int = 3,
    ) -> None:
        self._dict_service = dict_service
        self._grade_service = grade_service
        self._engine = FastenerRewriteGraphEngine(grade_service)
        self._beam_width = max(1, beam_width)
        self._max_hops = max(1, max_hops)
        self._graph_cache: dict[tuple[int, str], CompiledSynGraph] = {}
        self.invalidation_events: int = 0
        self._dict_service.register_invalidation_hook("fastener_syngraph", self.on_edition_changed)

    def on_edition_changed(self, edition: DictionaryEdition) -> None:
        self._graph_cache.clear()
        self.invalidation_events += 1

    def cache_size(self) -> int:
        return len(self._graph_cache)

    def expand_query(
        self,
        seed_term: str,
        source_grade: str,
        beam_width: int | None = None,
        max_hops: int | None = None,
    ) -> RewriteTreeResult:
        edition = self._dict_service.active_edition()
        cache_key = (edition.edition_id, edition.config_hash)
        compiled = self._graph_cache.get(cache_key)
        cache_hit = compiled is not None
        if compiled is None:
            # Drop stale entries if edition/config_hash drifted without hook
            self._graph_cache.clear()
            compiled = self._engine.compile_graph(edition)
            self._graph_cache[cache_key] = compiled

        return self._engine.expand_beam(
            graph=compiled,
            seed_term=seed_term,
            source_grade=source_grade,
            beam_width=beam_width if beam_width is not None else self._beam_width,
            max_hops=max_hops if max_hops is not None else self._max_hops,
            cache_hit=cache_hit,
        )
