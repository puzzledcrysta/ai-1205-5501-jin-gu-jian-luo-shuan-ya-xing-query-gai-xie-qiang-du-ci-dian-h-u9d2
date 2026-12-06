from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .bolt_dict_deploy import BoltDictDeployService
from .bolt_grade_norm import BoltGradeNormService
from .core import CatalogVault, load_bolt_defaults
from .fastener_syngraph import FastenerSyngraphService
from .fastener_trace_log import FastenerTraceLogService
from .tensile_block_gate import CandidateSkuSpec, TensileBlockGateService
from .thread_pitch_lexer import ThreadPitchLexerService
from .torque_match_scorer import TorqueMatchScorerService


def load_sample_catalog(catalog_path: str | Path | None = None) -> list[CandidateSkuSpec]:
    if catalog_path is not None:
        path = Path(catalog_path)
    else:
        path = Path(__file__).resolve().parents[2] / "sample_data" / "fastener_catalog_skus.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    return [CandidateSkuSpec(**item) for item in raw]


class FastenerBoltPipeline:
    """Top-level orchestrator connecting all 7 fastener query rewrite & compliance modules."""

    def __init__(
        self,
        db_path: str | Path,
        snapshot_dir: str | Path | None = None,
        config_path: str | Path | None = None,
    ) -> None:
        self.config = load_bolt_defaults(config_path)
        self.vault = CatalogVault(db_path)
        snap_base = Path(snapshot_dir) if snapshot_dir else Path(db_path).parent
        self.dict_deploy = BoltDictDeployService(
            self.vault, snapshot_path=str(snap_base / "active_edition.json")
        )
        self.lexer = ThreadPitchLexerService()
        self.grade_norm = BoltGradeNormService()
        self.syngraph = FastenerSyngraphService(
            dict_service=self.dict_deploy,
            grade_service=self.grade_norm,
            beam_width=int(self.config.get("beam_width", 4)),
            max_hops=int(self.config.get("max_rewrite_hops", 3)),
        )
        self.block_gate = TensileBlockGateService(
            dict_service=self.dict_deploy,
            grade_service=self.grade_norm,
        )
        self.scorer = TorqueMatchScorerService(
            temperature=float(self.config.get("softmax_temperature", 1.25)),
            ood_cutoff=float(self.config.get("ood_free_energy_cutoff", -0.35)),
        )
        self.trace_log = FastenerTraceLogService(
            vault=self.vault,
            dict_service=self.dict_deploy,
            snapshot_path=str(snap_base / "trace_snapshot.json"),
        )

    def process_query(
        self,
        raw_query: str,
        candidates: list[CandidateSkuSpec] | None = None,
        requested_torque_nm: float | None = None,
        check_time_utc: str = "2026-12-05T12:00:00Z",
    ) -> dict[str, Any]:
        pool = candidates if candidates is not None else load_sample_catalog()
        lexed = self.lexer.tokenize(raw_query)

        primary_grade = lexed.detected_grades[0] if lexed.detected_grades else "8.8"
        seed_term = self._build_seed_term(lexed.primary_diameter_mm, lexed.primary_pitch_mm, primary_grade, lexed.thread_system)
        rewrite_tree = self.syngraph.expand_query(seed_term=seed_term, source_grade=primary_grade)

        req_grade = lexed.detected_grades[0] if lexed.detected_grades else None
        req_sys = lexed.thread_system if lexed.thread_system in {"METRIC", "IMPERIAL"} else None
        verdict = self.block_gate.screen_candidates(
            candidates=pool,
            required_grade=req_grade,
            required_thread_system=req_sys,
            check_time_utc=check_time_utc,
        )
        score_card = self.scorer.score(
            lexed=lexed,
            rewrite_tree=rewrite_tree,
            approved_skus=list(verdict.approved_skus),
            requested_torque_nm=requested_torque_nm,
        )
        receipt = self.trace_log.record_execution(
            query_text=raw_query,
            rewrite_tree=rewrite_tree,
            verdict=verdict,
            score_card=score_card,
        )
        return {
            "receipt_id": receipt.receipt_id,
            "edition_id": receipt.edition_id,
            "config_hash": receipt.config_hash,
            "allowed": receipt.allowed,
            "reason_codes": list(receipt.reason_codes),
            "lexed": lexed.as_dict(),
            "rewrite_tree": rewrite_tree.as_dict(),
            "verdict": verdict.as_dict(),
            "score_card": score_card.as_dict(),
        }

    @staticmethod
    def _build_seed_term(
        dia_mm: float | None,
        pitch_mm: float | None,
        grade: str,
        thread_system: str,
    ) -> str:
        if thread_system == "IMPERIAL" and grade == "A490":
            return "UNC 1/2-13 A490"
        if dia_mm is not None and pitch_mm is not None:
            return f"M{dia_mm:g}x{pitch_mm:g}-{grade}"
        return f"GRADE-{grade}"


__all__ = ["FastenerBoltPipeline", "load_sample_catalog"]
