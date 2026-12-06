from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from fastener_bolt_query.bolt_dict_deploy import BoltDictDeployService
from fastener_bolt_query.bolt_grade_norm import BoltGradeNormService
from fastener_bolt_query.core import CatalogVault
from fastener_bolt_query.fastener_syngraph import FastenerSyngraphService


class TestFastenerSyngraph(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.vault = CatalogVault(Path(self._tmp.name) / "syn.db")
        self.dict_svc = BoltDictDeployService(self.vault)
        self.grade_svc = BoltGradeNormService()
        self.syn_svc = FastenerSyngraphService(
            dict_service=self.dict_svc,
            grade_service=self.grade_svc,
            beam_width=2,
            max_hops=3,
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_tarjan_scc_breaks_synonym_cycles(self) -> None:
        # cyclic edges A <-> B <-> C + self-loop must be broken via Tarjan SCC
        active = self.dict_svc.active_edition()
        cyclic_edges = [
            {"src": "M12x1.75-10.9", "dst": "DIN933-10.9", "grade": "10.9", "cost": 0.08},
            {"src": "DIN933-10.9", "dst": "ISO4017-10.9", "grade": "10.9", "cost": 0.12},
            {"src": "ISO4017-10.9", "dst": "M12x1.75-10.9", "grade": "10.9", "cost": 0.25},
            {"src": "DIN933-10.9", "dst": "DIN933-10.9", "grade": "10.9", "cost": 0.05},
        ]
        self.dict_svc.deploy_edition(
            expected_version=active.edition_id,
            edition_tag="ed-cyclic-test",
            min_allowed_grade="8.8",
            synonym_edges=cyclic_edges,
            recall_windows=[],
        )
        tree = self.syn_svc.expand_query("M12x1.75-10.9", source_grade="10.9")
        self.assertTrue(len(tree.broken_cycles) >= 1)
        self.assertGreaterEqual(len(tree.branches), 1)

    def test_beam_width_and_downgrade_blocking(self) -> None:
        # bounded beam search blocks strength downgrade (10.9 -> 8.8) while allowing upgrades
        active = self.dict_svc.active_edition()
        edges = [
            {"src": "M12x1.75-10.9", "dst": "OPT-8.8-BAD", "grade": "8.8", "cost": 0.01},
            {"src": "M12x1.75-10.9", "dst": "OPT-10.9-A", "grade": "10.9", "cost": 0.10},
            {"src": "M12x1.75-10.9", "dst": "OPT-10.9-B", "grade": "10.9", "cost": 0.20},
            {"src": "M12x1.75-10.9", "dst": "OPT-12.9-UP", "grade": "12.9", "cost": 0.30},
        ]
        self.dict_svc.deploy_edition(
            expected_version=active.edition_id,
            edition_tag="ed-beam-test",
            min_allowed_grade="8.8",
            synonym_edges=edges,
            recall_windows=[],
        )
        tree = self.syn_svc.expand_query("M12x1.75-10.9", source_grade="10.9", beam_width=2)
        self.assertLessEqual(len(tree.branches), 2)
        self.assertTrue(tree.beam_truncated)
        targets = {b.target_term for b in tree.branches}
        self.assertNotIn("OPT-8.8-BAD", targets)
        self.assertEqual(len(tree.blocked_downgrades), 1)
        self.assertEqual(tree.blocked_downgrades[0]["reason"], "TENSILE_DOWNGRADE_FORBIDDEN")

    def test_astm_a490_to_a325_downgrade_blocked(self) -> None:
        tree = self.syn_svc.expand_query("UNC 1/2-13 A490", source_grade="A490")
        targets = {b.target_term for b in tree.branches}
        self.assertIn("ASTM A490 1/2-13 Heavy Hex", targets)
        self.assertTrue(any(d["target_grade"] == "A325" for d in tree.blocked_downgrades))

    def test_cache_hit_within_same_edition(self) -> None:
        first = self.syn_svc.expand_query("M12x1.75-10.9", source_grade="10.9")
        second = self.syn_svc.expand_query("M12x1.75-10.9", source_grade="10.9")
        self.assertFalse(first.cache_hit)
        self.assertTrue(second.cache_hit)

    def test_cache_invalidation_on_deploy(self) -> None:
        self.syn_svc.expand_query("M12x1.75-10.9", source_grade="10.9")
        self.assertEqual(self.syn_svc.cache_size(), 1)
        active = self.dict_svc.active_edition()
        self.dict_svc.deploy_edition(
            expected_version=active.edition_id,
            edition_tag="ed-next",
            min_allowed_grade="10.9",
            synonym_edges=[e.as_dict() for e in active.synonym_edges],
            recall_windows=[],
        )
        self.assertEqual(self.syn_svc.cache_size(), 0)
        after = self.syn_svc.expand_query("M12x1.75-10.9", source_grade="10.9")
        self.assertFalse(after.cache_hit)

    def test_unknown_seed_returns_empty_branches(self) -> None:
        tree = self.syn_svc.expand_query("M99x4.0-10.9", source_grade="10.9")
        self.assertEqual(len(tree.branches), 0)


if __name__ == "__main__":
    unittest.main()
