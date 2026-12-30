"""Pure-Python deterministic baseline rankers for FreezeFrame candidate queues.

All baselines operate on the exact same extracted CandidateFeatures pool and use
identical deterministic tie-breaking: (-score, first_alert_at_utc, case_id).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from .features import CandidateFeatures, ensure_utc

ContributionMethod = Literal[
    "lightgbm_pred_contrib",
    "backend_pred_contrib",
    "heuristic_rule_terms",
    "none",
]


@dataclass(frozen=True)
class RankedCandidate:
    """Single ranked candidate entry produced by a baseline or trained ranker."""

    case_id: str
    rank: int
    score: float
    first_alert_at: datetime
    feature_contributions: dict[str, float] | None
    contribution_method: ContributionMethod
    contrib_bias: float | None = None
    explanation: tuple[str, ...] = ()
    warnings: tuple[str, ...] = field(default_factory=tuple)


def sort_and_assign_ranks(entries: Sequence[RankedCandidate]) -> list[RankedCandidate]:
    """Deterministically rank candidates by (-score, first_alert_at_utc, case_id)."""
    ordered = sorted(
        entries,
        key=lambda e: (-float(e.score), ensure_utc(e.first_alert_at), e.case_id),
    )
    return [
        RankedCandidate(
            case_id=e.case_id,
            rank=idx,
            score=float(e.score),
            first_alert_at=ensure_utc(e.first_alert_at),
            feature_contributions=e.feature_contributions,
            contribution_method=e.contribution_method,
            contrib_bias=e.contrib_bias,
            explanation=e.explanation,
            warnings=e.warnings,
        )
        for idx, e in enumerate(ordered, start=1)
    ]


class SenderCountRanker:
    """Baseline ranker ordering candidates solely by distinct incoming senders."""

    method = "sender_count"
    version = "sender-count-v1"

    def rank(self, items: Sequence[CandidateFeatures]) -> list[RankedCandidate]:
        raw: list[RankedCandidate] = []
        for feat in items:
            senders = float(feat.values["distinct_incoming_senders"] or 0)
            raw.append(
                RankedCandidate(
                    case_id=feat.case_id,
                    rank=0,
                    score=senders,
                    first_alert_at=feat.first_alert_at,
                    feature_contributions={"distinct_incoming_senders": senders},
                    contribution_method="heuristic_rule_terms",
                    explanation=(
                        f"{int(senders)} distinct incoming sender(s) visible at cutoff.",
                    ),
                    warnings=feat.warnings,
                )
            )
        return sort_and_assign_ranks(raw)


class GraphRuleRanker:
    """Transparent additive graph-rule baseline using safe visible-only features.

    Every score equals the exact sum of its reported feature_contributions.
    Merchant-like fan-in without circular flow keeps an explicit context note.
    """

    method = "rules"
    version = "graph-rule-v1"

    # Transparent rule weights (sum equals candidate score).
    W_CIRCULAR_FLOW = 3.0
    W_FORWARDING_50_125 = 2.0
    W_REVERSE_EDGE_24H = 1.5
    W_RAPID_RELAY_15M = 1.0
    W_SENDER_STEP = 0.2
    W_SENDER_CAP = 10
    W_HOP2_STEP = 0.1
    W_HOP2_CAP = 10

    def rank(self, items: Sequence[CandidateFeatures]) -> list[RankedCandidate]:
        raw: list[RankedCandidate] = []
        for feat in items:
            v = feat.values
            has_loop = int(v["circular_flow_indicator"] or 0) == 1
            fwd_ratio = v["forwarding_ratio"]
            fwd_in_band = (
                isinstance(fwd_ratio, (int, float))
                and 0.50 <= float(fwd_ratio) <= 1.25
            )
            has_rev = int(v["has_reverse_edge_24h"] or 0) == 1
            min_interval = v["min_recv_to_fwd_sec"]
            rapid_relay = (
                isinstance(min_interval, (int, float))
                and 0.0 < float(min_interval) <= 900.0
            )
            senders = int(v["distinct_incoming_senders"] or 0)
            hop2 = int(v["hop2_neighbor_count"] or 0)

            contribs: dict[str, float] = {
                "circular_flow_indicator": self.W_CIRCULAR_FLOW if has_loop else 0.0,
                "forwarding_ratio_in_50_125": self.W_FORWARDING_50_125 if fwd_in_band else 0.0,
                "has_reverse_edge_24h": self.W_REVERSE_EDGE_24H if has_rev else 0.0,
                "rapid_relay_under_15m": self.W_RAPID_RELAY_15M if rapid_relay else 0.0,
                "distinct_incoming_senders": round(
                    min(senders, self.W_SENDER_CAP) * self.W_SENDER_STEP, 6
                ),
                "hop2_neighbor_count": round(
                    min(hop2, self.W_HOP2_CAP) * self.W_HOP2_STEP, 6
                ),
            }
            score = round(sum(contribs.values()), 6)

            notes: list[str] = []
            if has_loop:
                notes.append("Strictly time-ordered circular flow detected within bounded search.")
            if fwd_in_band:
                notes.append(
                    f"Same-currency forwarding ratio {float(fwd_ratio):.2%} is within 50%-125%."
                )
            elif fwd_ratio is None:
                notes.append(
                    "Same-currency forwarding ratio unavailable (missing inflow or mixed/unknown currency)."
                )
            if has_rev:
                notes.append("Reverse-edge activity observed in prior 24h window.")
            if rapid_relay:
                notes.append(
                    f"Rapid receipt-to-forward transfer ({float(min_interval):.0f}s <= 900s)."
                )
            if senders >= 5 and not has_loop:
                notes.append(
                    "High fan-in without circular flow: verify legitimate merchant settlement context."
                )
            if not notes:
                notes.append("Low rule signal at current cutoff; rules-only heuristic score.")

            raw.append(
                RankedCandidate(
                    case_id=feat.case_id,
                    rank=0,
                    score=score,
                    first_alert_at=feat.first_alert_at,
                    feature_contributions=contribs,
                    contribution_method="heuristic_rule_terms",
                    explanation=tuple(notes),
                    warnings=feat.warnings,
                )
            )
        return sort_and_assign_ranks(raw)
