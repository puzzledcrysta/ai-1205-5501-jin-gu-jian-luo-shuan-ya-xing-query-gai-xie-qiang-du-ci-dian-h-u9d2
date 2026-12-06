from __future__ import annotations

import math

from ..fastener_syngraph.contracts import RewriteTreeResult
from ..tensile_block_gate.contracts import CandidateSkuSpec
from ..thread_pitch_lexer.contracts import LexedBoltQuery
from .contracts import ScoredBoltCandidate, TorqueScoreCard


def stable_logsumexp(values: list[float]) -> float:
    """Compute log(sum(exp(x_i))) stably via local max shift and math.fsum."""
    if not values:
        return -math.inf
    peak = max(values)
    if math.isinf(peak):
        return peak
    shifted = [math.exp(v - peak) for v in values]
    total = math.fsum(shifted)
    return peak + math.log(total)


def stable_softmax(logits: list[float], temperature: float = 1.0) -> list[float]:
    """Max-shifted softmax supporting extreme logits (e.g. +/-500) without overflow."""
    if not logits:
        return []
    if temperature <= 0.0:
        raise ValueError("Temperature must be strictly positive")
    scaled = [val / temperature for val in logits]
    lse = stable_logsumexp(scaled)
    probs = [math.exp(s - lse) for s in scaled]
    norm = math.fsum(probs)
    if norm <= 0.0:
        uniform = 1.0 / len(logits)
        return [uniform] * len(logits)
    return [p / norm for p in probs]


class TorqueCalibrator:
    """Computes torque/diameter/rewrite compatibility logits and Helmholtz free-energy OOD flag."""

    def __init__(self, temperature: float = 1.25, ood_cutoff: float = -0.35) -> None:
        if temperature <= 0.0:
            raise ValueError("Temperature must be positive")
        self.temperature = temperature
        self.ood_cutoff = ood_cutoff

    def compute_free_energy(self, logits: list[float]) -> float:
        if not logits:
            return 999.0
        scaled = [val / self.temperature for val in logits]
        return -self.temperature * stable_logsumexp(scaled)

    def score_candidates(
        self,
        lexed: LexedBoltQuery,
        rewrite_tree: RewriteTreeResult,
        approved_skus: list[CandidateSkuSpec],
        requested_torque_nm: float | None = None,
    ) -> TorqueScoreCard:
        # Reject immediately when lexing found no fastener domain signal
        has_domain_signal = (
            lexed.primary_diameter_mm is not None
            or bool(lexed.detected_grades)
            or bool(lexed.detected_coatings)
        )
        if not has_domain_signal:
            return TorqueScoreCard(
                scored_candidates=(),
                probabilities=(),
                free_energy=999.0,
                is_ood=True,
                ood_reason="OOD_NO_FASTENER_SIGNAL",
                temperature=self.temperature,
                ood_cutoff=self.ood_cutoff,
            )

        if not approved_skus:
            return TorqueScoreCard(
                scored_candidates=(),
                probabilities=(),
                free_energy=999.0,
                is_ood=True,
                ood_reason="NO_COMPLIANT_CANDIDATES",
                temperature=self.temperature,
                ood_cutoff=self.ood_cutoff,
            )

        branch_by_term = {
            branch.target_term.lower(): branch for branch in rewrite_tree.branches
        }
        logits: list[float] = []
        meta_rows: list[tuple[CandidateSkuSpec, float, str | None]] = []

        for sku in approved_skus:
            logit = 0.6
            if lexed.primary_diameter_mm is not None:
                dia_diff = abs(sku.diameter_mm - lexed.primary_diameter_mm)
                if dia_diff <= 0.25:
                    logit += 2.1
                elif dia_diff <= 1.0:
                    logit += 0.4
                else:
                    logit -= 3.2

            if lexed.primary_pitch_mm is not None:
                pitch_diff = abs(sku.pitch_mm - lexed.primary_pitch_mm)
                logit += 1.2 if pitch_diff <= 0.1 else -1.5

            if lexed.detected_grades and sku.grade_code in lexed.detected_grades:
                logit += 1.4

            if lexed.detected_coatings and sku.coating in lexed.detected_coatings:
                logit += 0.8

            matched_branch: str | None = None
            spec_lower = sku.spec_text.lower()
            for term, branch in branch_by_term.items():
                if any(tok in spec_lower for tok in term.split() if len(tok) >= 3):
                    logit += max(0.2, 1.0 - branch.cumulative_cost)
                    matched_branch = branch.target_term
                    break

            torque_delta_ratio = 0.0
            if requested_torque_nm and requested_torque_nm > 0.0:
                torque_delta_ratio = abs(sku.recommended_torque_nm - requested_torque_nm) / requested_torque_nm
                logit += max(-2.5, 1.0 - 3.0 * torque_delta_ratio)

            logits.append(round(logit, 6))
            meta_rows.append((sku, round(torque_delta_ratio, 6), matched_branch))

        free_energy = self.compute_free_energy(logits)
        is_ood = free_energy > self.ood_cutoff
        probs = stable_softmax(logits, temperature=self.temperature)

        scored = [
            ScoredBoltCandidate(
                sku_id=sku.sku_id,
                spec_text=sku.spec_text,
                grade_code=sku.grade_code,
                raw_logit=logit,
                probability=round(prob, 8),
                torque_delta_ratio=delta_ratio,
                matched_rewrite_branch=branch_name,
            )
            for (sku, delta_ratio, branch_name), logit, prob in zip(meta_rows, logits, probs)
        ]
        scored.sort(key=lambda item: (-item.probability, item.sku_id))

        return TorqueScoreCard(
            scored_candidates=tuple(scored),
            probabilities=tuple(round(p, 8) for p in probs),
            free_energy=round(free_energy, 6),
            is_ood=is_ood,
            ood_reason="OOD_FREE_ENERGY_EXCEEDED" if is_ood else None,
            temperature=self.temperature,
            ood_cutoff=self.ood_cutoff,
        )
