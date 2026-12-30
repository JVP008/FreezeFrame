"""Ordered risk proximity propagation (SRS GR-06).

Exact formula:
    proximity(u) = 0.5 ** shortest_valid_ordered_hop_count(anchor -> u)

For a flagged anchor itself, hop_count = 0 so proximity = 1.
For multiple anchors, take the minimum valid ordered hop count (maximum proximity).
Alternative paths are NEVER summed.
This metric is graph distance proximity, NOT a fraud probability or predicted risk.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import timedelta
from fractions import Fraction

from .constants import (
    MULTI_HOP_MAX_HOPS,
    MULTI_HOP_MAX_TRANSFERS,
    RISK_PROXIMITY_DECAY,
    RISK_PROXIMITY_DISCLAIMER,
)
from .graph import TransactionMultigraph
from .multihop import MultiHopTrace, trace_multi_hop


@dataclass(frozen=True)
class AccountProximity:
    """Proximity record for a single account reachable from at least one anchor."""

    account_id: str
    source_anchor: str
    shortest_hop_count: int
    proximity_exact: Fraction
    proximity: float
    shortest_path_transfer_ids: tuple[str, ...]
    metric_kind: str = "graph_proximity"
    is_fraud_probability: bool = False


@dataclass(frozen=True)
class RiskProximityResult:
    """Deterministic proximity propagation result across one or more flagged anchors."""

    anchors: tuple[str, ...]
    scores: dict[str, AccountProximity]
    traces: dict[str, MultiHopTrace]
    truncated: bool
    truncation_reason: str | None
    inspected_transfers: int
    max_hops: int
    max_transfers: int
    metric_kind: str = "graph_proximity"
    is_fraud_probability: bool = False
    disclaimer: str = RISK_PROXIMITY_DISCLAIMER
    warnings: tuple[str, ...] = ()


def compute_risk_proximity(
    graph: TransactionMultigraph,
    anchors: Iterable[str],
    *,
    max_hops: int = MULTI_HOP_MAX_HOPS,
    max_transfers: int = MULTI_HOP_MAX_TRANSFERS,
    require_strictly_increasing_time: bool = True,
    window: timedelta | None = None,
    include_return_to_start: bool = False,
) -> RiskProximityResult:
    """Propagate exact 0.5 ** hop_count proximity from flagged anchors.

    Never sums alternative paths; never labels the result a fraud probability.
    """
    unique_anchors = tuple(sorted({a for a in anchors}))
    best_by_account: dict[str, AccountProximity] = {}
    traces: dict[str, MultiHopTrace] = {}
    trunc_reasons: list[str] = []
    warnings: list[str] = []
    total_inspected = 0
    effective_hops = min(max_hops, MULTI_HOP_MAX_HOPS) if max_hops >= 1 else max_hops
    effective_transfers = (
        min(max_transfers, MULTI_HOP_MAX_TRANSFERS) if max_transfers >= 1 else max_transfers
    )

    for anchor in unique_anchors:
        trace = trace_multi_hop(
            graph,
            anchor,
            max_hops=max_hops,
            max_transfers=max_transfers,
            require_strictly_increasing_time=require_strictly_increasing_time,
            window=window,
            include_return_to_start=include_return_to_start,
        )
        traces[anchor] = trace
        effective_hops = trace.max_hops
        effective_transfers = trace.max_transfers
        total_inspected += trace.inspected_transfers
        if trace.truncated and trace.truncation_reason:
            trunc_reasons.append(f"{anchor}: {trace.truncation_reason}")
        warnings.extend(trace.warnings)

        for acct, hops in trace.shortest_hops.items():
            exact = RISK_PROXIMITY_DECAY ** hops
            path_ids = trace.shortest_paths[acct]
            candidate = AccountProximity(
                account_id=acct,
                source_anchor=anchor,
                shortest_hop_count=hops,
                proximity_exact=exact,
                proximity=float(exact),
                shortest_path_transfer_ids=path_ids,
            )
            current = best_by_account.get(acct)
            if current is None:
                best_by_account[acct] = candidate
            elif (
                candidate.shortest_hop_count < current.shortest_hop_count
                or (
                    candidate.shortest_hop_count == current.shortest_hop_count
                    and (candidate.source_anchor, candidate.shortest_path_transfer_ids)
                    < (current.source_anchor, current.shortest_path_transfer_ids)
                )
            ):
                best_by_account[acct] = candidate

    # Deduplicate warnings while preserving deterministic order.
    dedup_warnings = tuple(dict.fromkeys(warnings))
    truncated = bool(trunc_reasons)
    truncation_reason = "; ".join(trunc_reasons) if trunc_reasons else None

    return RiskProximityResult(
        anchors=unique_anchors,
        scores=dict(sorted(best_by_account.items())),
        traces=traces,
        truncated=truncated,
        truncation_reason=truncation_reason,
        inspected_transfers=total_inspected,
        max_hops=effective_hops,
        max_transfers=effective_transfers,
        warnings=dedup_warnings,
    )
