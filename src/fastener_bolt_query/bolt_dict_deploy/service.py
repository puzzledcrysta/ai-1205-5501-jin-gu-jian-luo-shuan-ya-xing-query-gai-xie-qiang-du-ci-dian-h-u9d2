from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..core import CatalogVault
from .contracts import DeployResult, DictionaryEdition
from .edition_store import BoltEditionStore


class BoltDictDeployService:
    """Public service managing fastener dictionary deployments and downstream invalidations."""

    def __init__(self, vault: CatalogVault, snapshot_path: str | None = None) -> None:
        self._store = BoltEditionStore(vault, snapshot_path=snapshot_path)
        self._listeners: list[tuple[str, Callable[[DictionaryEdition], None]]] = []
        self._store.ensure_seeded()

    def register_invalidation_hook(
        self, consumer_name: str, callback: Callable[[DictionaryEdition], None]
    ) -> None:
        self._listeners.append((consumer_name, callback))

    def active_edition(self) -> DictionaryEdition:
        return self._store.get_active_edition()

    def list_history(self) -> list[DictionaryEdition]:
        return self._store.list_editions()

    def deploy_edition(
        self,
        expected_version: int,
        edition_tag: str,
        min_allowed_grade: str,
        synonym_edges: list[dict[str, Any]],
        recall_windows: list[dict[str, Any]],
        allow_metric_imperial_cross: bool = False,
        block_zinc_12_9_hydrogen_risk: bool = True,
    ) -> DeployResult:
        edition, prev_id = self._store.deploy_edition(
            expected_version=expected_version,
            edition_tag=edition_tag,
            min_allowed_grade=min_allowed_grade,
            synonym_edges=synonym_edges,
            recall_windows=recall_windows,
            allow_metric_imperial_cross=allow_metric_imperial_cross,
            block_zinc_12_9_hydrogen_risk=block_zinc_12_9_hydrogen_risk,
        )
        notified: list[str] = []
        for name, cb in self._listeners:
            cb(edition)
            notified.append(name)
        return DeployResult(
            edition=edition,
            previous_edition_id=prev_id,
            notified_consumers=tuple(notified),
        )

    def rollback_edition(self, expected_version: int, target_edition_id: int) -> DeployResult:
        edition, prev_id = self._store.rollback_edition(
            expected_version=expected_version,
            target_edition_id=target_edition_id,
        )
        notified: list[str] = []
        for name, cb in self._listeners:
            cb(edition)
            notified.append(name)
        return DeployResult(
            edition=edition,
            previous_edition_id=prev_id,
            notified_consumers=tuple(notified),
        )
