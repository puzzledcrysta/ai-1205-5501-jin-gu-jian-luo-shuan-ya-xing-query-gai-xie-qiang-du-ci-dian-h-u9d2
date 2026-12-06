from __future__ import annotations

from ..fastener_syngraph.contracts import RewriteTreeResult
from ..tensile_block_gate.contracts import CandidateSkuSpec
from ..thread_pitch_lexer.contracts import LexedBoltQuery
from .contracts import TorqueScoreCard
from .torque_calibrator import TorqueCalibrator, stable_logsumexp, stable_softmax


class TorqueMatchScorerService:
    """Public service for temperature-calibrated torque scoring and OOD abstention."""

    def __init__(self, temperature: float = 1.25, ood_cutoff: float = -0.35) -> None:
        self._calibrator = TorqueCalibrator(temperature=temperature, ood_cutoff=ood_cutoff)

    def score(
        self,
        lexed: LexedBoltQuery,
        rewrite_tree: RewriteTreeResult,
        approved_skus: list[CandidateSkuSpec],
        requested_torque_nm: float | None = None,
    ) -> TorqueScoreCard:
        return self._calibrator.score_candidates(
            lexed=lexed,
            rewrite_tree=rewrite_tree,
            approved_skus=approved_skus,
            requested_torque_nm=requested_torque_nm,
        )

    def calibrated_softmax(self, logits: list[float], temperature: float = 1.0) -> list[float]:
        return stable_softmax(logits, temperature=temperature)

    def logsumexp(self, logits: list[float]) -> float:
        return stable_logsumexp(logits)
