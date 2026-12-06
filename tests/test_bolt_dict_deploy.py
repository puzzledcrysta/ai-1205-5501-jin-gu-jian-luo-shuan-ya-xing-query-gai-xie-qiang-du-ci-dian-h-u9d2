from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from fastener_bolt_query.bolt_dict_deploy import BoltDictDeployService
from fastener_bolt_query.core import (
    CatalogVault,
    EditionNotFoundError,
    StaleDictionaryRevisionError,
)


class TestBoltDictDeploy(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "dict.db"
        self.snap_path = Path(self._tmp.name) / "active_edition.json"
        self.vault = CatalogVault(self.db_path)
        self.svc = BoltDictDeployService(self.vault, snapshot_path=str(self.snap_path))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_initial_seed_and_wal_mode_enabled(self) -> None:
        active = self.svc.active_edition()
        self.assertEqual(active.edition_id, 1)
        self.assertEqual(len(active.config_hash), 64)
        with self.vault.read_conn() as conn:
            mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        self.assertEqual(str(mode).lower(), "wal")

    def test_optimistic_lock_rejects_stale_edition(self) -> None:
        # stale expected_version rejected atomically via BEGIN IMMEDIATE CAS
        ed1 = self.svc.active_edition()
        res2 = self.svc.deploy_edition(
            expected_version=ed1.edition_id,
            edition_tag="ed-2026.12-r2",
            min_allowed_grade="10.9",
            synonym_edges=[],
            recall_windows=[],
        )
        self.assertEqual(res2.edition.edition_id, 2)
        with self.assertRaises(StaleDictionaryRevisionError) as ctx:
            self.svc.deploy_edition(
                expected_version=ed1.edition_id,
                edition_tag="ed-stale-overwrite",
                min_allowed_grade="4.8",
                synonym_edges=[],
                recall_windows=[],
            )
        self.assertEqual(ctx.exception.actual_version, 2)
        self.assertEqual(self.svc.active_edition().edition_tag, "ed-2026.12-r2")

    def test_config_hash_deterministic_for_reordered_edges(self) -> None:
        e1 = self.svc.active_edition()
        edges_a = [
            {"src": "A", "dst": "B", "grade": "10.9", "cost": 0.1},
            {"src": "C", "dst": "D", "grade": "12.9", "cost": 0.2},
        ]
        edges_b = [edges_a[1], edges_a[0]]
        r1 = self.svc.deploy_edition(e1.edition_id, "tag-x", "8.8", edges_a, [])
        r2 = self.svc.deploy_edition(r1.edition.edition_id, "tag-x", "8.8", edges_b, [])
        self.assertEqual(r1.edition.config_hash, r2.edition.config_hash)

    def test_rollback_restores_previous_edition_and_hash(self) -> None:
        e1 = self.svc.active_edition()
        r2 = self.svc.deploy_edition(e1.edition_id, "ed-r2", "10.9", [], [])
        rb = self.svc.rollback_edition(expected_version=r2.edition.edition_id, target_edition_id=e1.edition_id)
        self.assertEqual(rb.edition.edition_id, e1.edition_id)
        self.assertEqual(rb.edition.config_hash, e1.config_hash)

    def test_rollback_unknown_edition_raises(self) -> None:
        e1 = self.svc.active_edition()
        with self.assertRaises(EditionNotFoundError):
            self.svc.rollback_edition(expected_version=e1.edition_id, target_edition_id=999)

    def test_atomic_snapshot_written_on_deploy(self) -> None:
        self.assertTrue(self.snap_path.is_file())
        data = json.loads(self.snap_path.read_text(encoding="utf-8"))
        self.assertEqual(data["edition_id"], 1)


if __name__ == "__main__":
    unittest.main()
