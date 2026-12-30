"""Deterministic, time-cutoff-safe feature extraction for FreezeFrame ranking.

Design invariants:
  - Uses ONLY transfers where occurred_at <= as_of AND observed_at <= as_of
    AND available_at <= as_of (all normalized to UTC). Naive timestamps fail loudly.
  - Self-transfers (sender_id == receiver_id) are excluded from graph state,
    ratios, reverse edges, circular flows, hop neighborhoods, and timing intervals.
  - Multi-currency and unknown-scale safety: NEVER sums amounts across mixed
    currencies or mixed/null scales. Incoming flows are keyed strictly by
    (receiver_id, received_currency, received_currency_scale) using received_minor;
    outgoing flows are keyed by (sender_id, paid_currency, paid_currency_scale)
    using paid_minor (avoids the Phase D paid-side key bug documented by Charu).
  - Missing ratios and receipt-to-forward intervals stay None (never silently
    imputed to 0). Explicit binary flags distinguish missing from zero.
  - Strictly prohibits raw account/bank/transfer IDs, answer keys, labels,
    pattern IDs, scenario names, complaint outcomes, future data, and
    target-derived ranking keys.
"""

from __future__ import annotations

import math
from collections import defaultdict, deque
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from statistics import median
from typing import Any

from api.shared.models import NormalizedTransfer

FEATURE_SCHEMA_VERSION = "ml-features-v1"

RELAY_WINDOW = timedelta(minutes=15)
VELOCITY_LOOKBACK = timedelta(hours=6)
REVERSE_EDGE_WINDOW = timedelta(hours=24)
HOP_LIMIT = 6
SCAN_LIMIT = 200

FEATURE_NAMES: tuple[str, ...] = (
    "distinct_incoming_senders",
    "distinct_outgoing_receivers",
    "incoming_tx_count",
    "outgoing_tx_count",
    "forwarding_ratio",
    "has_same_currency_inflow",
    "multi_currency_or_unscaled",
    "min_recv_to_fwd_sec",
    "median_recv_to_fwd_sec",
    "no_earlier_receipt",
    "tx_velocity_per_min",
    "reverse_edge_count_24h",
    "has_reverse_edge_24h",
    "new_receiver_edge_count",
    "circular_flow_indicator",
    "circular_flow_count",
    "hop1_neighbor_count",
    "hop2_neighbor_count",
    "hop_search_truncated",
    "in_to_out_tx_ratio_6h",
    "log_max_paid_minor_norm",
    "paid_to_median_anchor_ratio",
    "evidence_count",
    "anchor_count",
    "hour_of_day_utc",
)

# Exact prohibited column names aligned with SRS DET-03 and Charu's Phase E protocol.
PROHIBITED_FEATURES: frozenset[str] = frozenset(
    {
        # Raw identifiers
        "account_id",
        "anchor_account",
        "anchor_accounts",
        "bank_name",
        "case_id",
        "entity_id",
        "entity_name",
        "from_account",
        "from_bank",
        "payer_id",
        "receiver_id",
        "row_number",
        "run_id",
        "sender_id",
        "source_row_id",
        "to_account",
        "to_bank",
        "transfer_id",
        # Answer keys, labels, outcomes, scenario/pattern metadata
        "answer_key",
        "complaint_outcome",
        "decision",
        "ground_truth",
        "is_laundering",
        "label",
        "labels",
        "outcome",
        "pattern_block_id",
        "pattern_description",
        "pattern_id",
        "pattern_type",
        "review_decision",
        "review_id",
        "ring_id",
        "scenario",
        "scenario_name",
        "target",
        "y",
        # Target-derived ranking keys / future leaks
        "future_amount",
        "future_tx_count",
        "oracle_rank",
        "rank_label",
        "target_rank",
        # Excluded Phase D feature with paid-side incoming-flow key bug
        "same_curr_ratio_in_50_125",
        # Cross-currency / raw receiving currency leaks from Phase E
        "is_cross_currency",
        "receiving_currency",
    }
)

FORMAT_SHORTCUT_FEATURES: frozenset[str] = frozenset(
    {
        "payment_format",
        "is_ach",
        "is_ach_control",
    }
)

_PROHIBITED_SUBSTRINGS: tuple[str, ...] = (
    "is_laundering",
    "answer_key",
    "ground_truth",
    "pattern_id",
    "pattern_type",
    "ring_id",
    "scenario_name",
    "complaint_outcome",
    "account_id",
    "sender_id",
    "receiver_id",
    "transfer_id",
    "source_row_id",
    "bank_name",
    "entity_id",
    "future_",
    "oracle_",
    "target_",
    "review_",
    "label",
)


class ProhibitedFeatureError(ValueError):
    """Raised when a prohibited ID, label, answer key, or excluded column is requested."""


class TemporalLeakageError(ValueError):
    """Raised when a timestamp lacks timezone info or a candidate occurs after as_of."""


CurrencyKey = tuple[str, int | None]


@dataclass(frozen=True)
class CandidateInput:
    """Minimal detector-agnostic candidate description for feature extraction and ranking."""

    case_id: str
    anchor_accounts: tuple[str, ...]
    evidence_ids: tuple[str, ...]
    first_alert_at: datetime
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class CandidateFeatures:
    """Extracted feature values and non-model audit diagnostics for a single candidate."""

    case_id: str
    first_alert_at: datetime
    as_of: datetime
    values: dict[str, float | int | None]
    per_currency_ratios: dict[str, float | None] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()


def ensure_utc(value: datetime, *, field_name: str = "timestamp") -> datetime:
    """Normalize a timezone-aware datetime to UTC; reject naive datetimes."""
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise TemporalLeakageError(f"{field_name} must be a timezone-aware datetime.")
    return value.astimezone(timezone.utc)


def validate_feature_names(
    names: Sequence[str],
    *,
    allow_payment_format: bool = False,
) -> None:
    """Reject prohibited IDs, labels, answer keys, future fields, and excluded columns."""
    seen: set[str] = set()
    for raw in names:
        if not isinstance(raw, str) or not raw.strip():
            raise ProhibitedFeatureError(f"Invalid empty feature name: {raw!r}")
        low = raw.strip().lower()
        if low in seen:
            raise ProhibitedFeatureError(f"Duplicate feature name: {raw!r}")
        seen.add(low)
        if low in PROHIBITED_FEATURES:
            raise ProhibitedFeatureError(f"Prohibited feature requested: {raw!r}")
        if not allow_payment_format and low in FORMAT_SHORTCUT_FEATURES:
            raise ProhibitedFeatureError(f"Payment format shortcut feature disallowed: {raw!r}")
        for token in _PROHIBITED_SUBSTRINGS:
            if token in low:
                raise ProhibitedFeatureError(
                    f"Prohibited identifier/label token {token!r} in feature name: {raw!r}"
                )


def _coerce_candidate(candidate: CandidateInput | Any) -> CandidateInput:
    """Accept CandidateInput or duck-typed objects like api.app.detector_adapter.Finding."""
    if isinstance(candidate, CandidateInput):
        return candidate
    case_id = getattr(candidate, "case_id")
    anchors = tuple(getattr(candidate, "anchor_accounts"))
    ev_ids = tuple(getattr(candidate, "evidence_ids")) + tuple(
        getattr(candidate, "later_evidence_ids", ())
    )
    first_alert_at = getattr(candidate, "first_alert_at")
    reasons = tuple(getattr(candidate, "reasons", ())) + tuple(
        getattr(candidate, "later_reasons", ())
    )
    return CandidateInput(
        case_id=str(case_id),
        anchor_accounts=anchors,
        evidence_ids=ev_ids,
        first_alert_at=first_alert_at,
        reasons=reasons,
    )


def filter_visible_transfers(
    transfers: Iterable[NormalizedTransfer],
    as_of: datetime,
) -> list[NormalizedTransfer]:
    """Return transfers strictly visible at or before as_of, in deterministic order.

    Requires occurred_at <= as_of AND observed_at <= as_of AND available_at <= as_of.
    Sorting strictly by (occurred_at, available_at, transfer_id) removes any input-row-order
    dependence.
    """
    cutoff = ensure_utc(as_of, field_name="as_of")
    visible: list[NormalizedTransfer] = []
    for tx in transfers:
        occ = ensure_utc(tx.occurred_at, field_name=f"{tx.transfer_id}.occurred_at")
        obs = ensure_utc(tx.observed_at, field_name=f"{tx.transfer_id}.observed_at")
        avail = (
            ensure_utc(tx.available_at, field_name=f"{tx.transfer_id}.available_at")
            if tx.available_at is not None
            else max(occ, obs)
        )
        if occ <= cutoff and obs <= cutoff and avail <= cutoff:
            visible.append(tx)
    visible.sort(
        key=lambda r: (
            ensure_utc(r.occurred_at),
            ensure_utc(r.available_at)
            if r.available_at is not None
            else max(ensure_utc(r.occurred_at), ensure_utc(r.observed_at)),
            r.transfer_id,
        )
    )
    return visible


def _currency_label(key: CurrencyKey) -> str:
    curr, scale = key
    return f"{curr}:scale={scale if scale is not None else 'unknown'}"


def _count_bounded_cycles(
    anchors: set[str],
    outgoing: dict[str, list[NormalizedTransfer]],
    *,
    hop_limit: int = HOP_LIMIT,
    scan_limit: int = SCAN_LIMIT,
) -> tuple[int, bool]:
    """Count distinct strictly time-increasing closed cycles returning to an anchor (GR-04/GR-05).

    Stops each branch at closure; bounds explored transfers per starting anchor to scan_limit.
    """
    found_cycles: set[tuple[str, ...]] = set()
    truncated = False

    for start in sorted(anchors):
        explored = 0
        # Stack items: (current_node, last_occurred_at, edge_path, visited_nodes_excl_start)
        initial_edges = sorted(
            outgoing.get(start, ()), key=lambda r: (r.occurred_at, r.transfer_id)
        )
        stack: list[tuple[str, datetime, tuple[str, ...], frozenset[str]]] = []
        for edge in reversed(initial_edges):
            if edge.sender_id == edge.receiver_id:
                continue
            stack.append((edge.receiver_id, edge.occurred_at, (edge.transfer_id,), frozenset()))

        while stack:
            if explored >= scan_limit:
                truncated = True
                break
            node, last_time, path, visited = stack.pop()
            explored += 1

            if node == start:
                if len(path) >= 2:
                    # Canonicalize rotation so one physical cycle counts once across anchors.
                    rotations = [path[i:] + path[:i] for i in range(len(path))]
                    found_cycles.add(min(rotations))
                # Stop branch at closure per GR-04.
                continue

            if len(path) >= hop_limit or node in visited:
                continue

            next_visited = visited | {node}
            next_edges = sorted(
                outgoing.get(node, ()), key=lambda r: (r.occurred_at, r.transfer_id)
            )
            for edge in reversed(next_edges):
                if edge.sender_id == edge.receiver_id:
                    continue
                if edge.occurred_at <= last_time:
                    # Strictly increasing time required (ties rejected per GR-04).
                    continue
                stack.append(
                    (edge.receiver_id, edge.occurred_at, (*path, edge.transfer_id), next_visited)
                )

    return len(found_cycles), truncated


def _bounded_hop_neighbors(
    anchors: set[str],
    undirected: dict[str, list[str]],
    *,
    scan_limit: int = SCAN_LIMIT,
) -> tuple[int, int, bool]:
    """Return (hop1_count, hop2_count, truncated) for non-self 1- and 2-hop neighborhood."""
    explored = 0
    truncated = False
    hop1: set[str] = set()
    hop2: set[str] = set()

    for start in sorted(anchors):
        for nbr in sorted(set(undirected.get(start, ()))):
            if explored >= scan_limit:
                truncated = True
                break
            explored += 1
            if nbr not in anchors:
                hop1.add(nbr)
        if truncated:
            break

    if not truncated:
        for mid in sorted(hop1):
            for nbr in sorted(set(undirected.get(mid, ()))):
                if explored >= scan_limit:
                    truncated = True
                    break
                explored += 1
                if nbr not in anchors and nbr not in hop1:
                    hop2.add(nbr)
            if truncated:
                break

    return len(hop1), len(hop2), truncated


def extract_candidate_features(
    candidate: CandidateInput | Any,
    visible_transfers: Sequence[NormalizedTransfer],
    *,
    as_of: datetime,
) -> CandidateFeatures:
    """Compute time-cutoff-safe, currency-safe numeric features for one candidate.

    Always re-filters ``visible_transfers`` against ``as_of`` defensively so even
    direct callers passing unfiltered rows cannot leak future data.
    """
    cutoff = ensure_utc(as_of, field_name="as_of")
    cand = _coerce_candidate(candidate)
    alert_at = ensure_utc(cand.first_alert_at, field_name=f"{cand.case_id}.first_alert_at")
    if alert_at > cutoff:
        raise TemporalLeakageError(
            f"Candidate {cand.case_id!r} first_alert_at ({alert_at.isoformat()}) "
            f"exceeds as_of ({cutoff.isoformat()})."
        )

    safe_txs = filter_visible_transfers(visible_transfers, cutoff)
    visible_by_id = {tx.transfer_id: tx for tx in safe_txs}

    anchors = sorted({a for a in cand.anchor_accounts if a})
    anchor_set = set(anchors)

    # Non-self visible graph index.
    incoming: dict[str, list[NormalizedTransfer]] = defaultdict(list)
    outgoing: dict[str, list[NormalizedTransfer]] = defaultdict(list)
    undirected: dict[str, list[str]] = defaultdict(list)
    for tx in safe_txs:
        if tx.sender_id == tx.receiver_id:
            continue
        incoming[tx.receiver_id].append(tx)
        outgoing[tx.sender_id].append(tx)
        undirected[tx.sender_id].append(tx.receiver_id)
        undirected[tx.receiver_id].append(tx.sender_id)

    distinct_senders: set[str] = set()
    distinct_receivers: set[str] = set()
    in_txs: list[NormalizedTransfer] = []
    out_txs: list[NormalizedTransfer] = []
    for anchor in anchors:
        for tx in incoming.get(anchor, ()):
            in_txs.append(tx)
            if tx.sender_id not in anchor_set:
                distinct_senders.add(tx.sender_id)
        for tx in outgoing.get(anchor, ()):
            out_txs.append(tx)
            if tx.receiver_id not in anchor_set:
                distinct_receivers.add(tx.receiver_id)

    # Multi-currency & scale bookkeeping (strictly received side for inflow, paid side for outflow).
    in_by_curr: dict[CurrencyKey, int] = defaultdict(int)
    in_amounts_by_curr: dict[CurrencyKey, list[int]] = defaultdict(list)
    out_by_curr: dict[CurrencyKey, int] = defaultdict(int)
    out_amounts_by_curr: dict[CurrencyKey, list[int]] = defaultdict(list)
    all_curr_keys: set[CurrencyKey] = set()
    has_unscaled = False

    for tx in in_txs:
        key: CurrencyKey = (tx.received_currency, tx.received_currency_scale)
        all_curr_keys.add(key)
        if tx.received_currency_scale is None:
            has_unscaled = True
        else:
            in_by_curr[key] += tx.received_minor
            in_amounts_by_curr[key].append(tx.received_minor)

    for tx in out_txs:
        key = (tx.paid_currency, tx.paid_currency_scale)
        all_curr_keys.add(key)
        if tx.paid_currency_scale is None:
            has_unscaled = True
        else:
            out_by_curr[key] += tx.paid_minor
            out_amounts_by_curr[key].append(tx.paid_minor)

    # Also detect if any anchor transfer has mismatched paid vs received currency/scale.
    for tx in in_txs + out_txs:
        if (
            tx.paid_currency != tx.received_currency
            or tx.paid_currency_scale != tx.received_currency_scale
        ):
            all_curr_keys.add((tx.paid_currency, tx.paid_currency_scale))
            all_curr_keys.add((tx.received_currency, tx.received_currency_scale))
            if tx.paid_currency_scale is None or tx.received_currency_scale is None:
                has_unscaled = True

    multi_currency_or_unscaled = 1 if (has_unscaled or len(all_curr_keys) > 1) else 0
    warnings: list[str] = []
    if multi_currency_or_unscaled:
        warnings.append(
            "Mixed currencies or unknown currency scale detected; cross-currency sums suppressed."
        )

    # Per-currency forwarding ratios (audit diagnostics) using rolling 15-min relay window
    # ending at each outgoing transfer, keyed strictly by (currency, scale).
    per_currency_ratios: dict[str, float | None] = {}
    for key in sorted(all_curr_keys, key=lambda k: (k[0], -1 if k[1] is None else k[1])):
        curr, scale = key
        label = _currency_label(key)
        if scale is None:
            per_currency_ratios[label] = None
            continue
        inflow_total = in_by_curr.get(key, 0)
        outflow_total = out_by_curr.get(key, 0)
        if inflow_total <= 0:
            per_currency_ratios[label] = None
        else:
            per_currency_ratios[label] = outflow_total / inflow_total

    # Scalar forwarding_ratio & amount-scale features: defined ONLY for single currency with known scale.
    forwarding_ratio: float | None = None
    has_same_currency_inflow = 0
    log_max_paid_minor_norm: float | None = None
    paid_to_median_anchor_ratio: float | None = None

    if not multi_currency_or_unscaled and len(all_curr_keys) == 1:
        single_key = next(iter(all_curr_keys))
        _, single_scale = single_key
        assert single_scale is not None
        # Compute per-anchor rolling 15-min window ratios across EVERY outgoing transfer
        # so multi-anchor hops (e.g. A->B) are evaluated independently per account without
        # double-counting inside a summed denominator, and an earlier relay is never erased
        # by a later unrelated transfer. Take the maximum observed window ratio.
        anchor_window_ratios: list[float] = []
        for anchor in anchors:
            anchor_in = [
                tx
                for tx in incoming.get(anchor, ())
                if (tx.received_currency, tx.received_currency_scale) == single_key
            ]
            anchor_out = [
                tx
                for tx in outgoing.get(anchor, ())
                if (tx.paid_currency, tx.paid_currency_scale) == single_key
            ]
            for out_tx in anchor_out:
                out_time = out_tx.occurred_at
                recent_in = sum(
                    tx.received_minor
                    for tx in anchor_in
                    if out_time - RELAY_WINDOW <= tx.occurred_at < out_time
                )
                if recent_in <= 0:
                    continue
                recent_out = sum(
                    tx.paid_minor
                    for tx in anchor_out
                    if out_time - RELAY_WINDOW <= tx.occurred_at <= out_time
                )
                anchor_window_ratios.append(recent_out / recent_in)

        if anchor_window_ratios:
            forwarding_ratio = max(anchor_window_ratios)
            has_same_currency_inflow = 1
        elif in_by_curr.get(single_key, 0) > 0:
            has_same_currency_inflow = 1
            forwarding_ratio = out_by_curr.get(single_key, 0) / in_by_curr[single_key]

        out_amts = out_amounts_by_curr.get(single_key, [])
        if out_amts:
            max_paid_units = max(out_amts) / (10**single_scale)
            log_max_paid_minor_norm = math.log1p(max_paid_units)
            in_amts = in_amounts_by_curr.get(single_key, [])
            if in_amts:
                med_in = float(median(in_amts))
                if med_in > 0:
                    paid_to_median_anchor_ratio = max(out_amts) / med_in

    # Strictly positive elapsed receipt-to-forward intervals (in seconds) per anchor.
    # Missing stays None (never silently imputed to 0).
    intervals_sec: list[float] = []
    for anchor in anchors:
        in_times = [tx.occurred_at for tx in incoming.get(anchor, ())]
        if not in_times:
            continue
        for out_tx in outgoing.get(anchor, ()):
            prior_same_curr = [
                tx.occurred_at
                for tx in incoming.get(anchor, ())
                if tx.occurred_at < out_tx.occurred_at
                and tx.received_currency == out_tx.paid_currency
                and tx.received_currency_scale == out_tx.paid_currency_scale
            ]
            if prior_same_curr:
                latest_in = max(prior_same_curr)
                intervals_sec.append((out_tx.occurred_at - latest_in).total_seconds())

    if intervals_sec:
        min_recv_to_fwd_sec: float | None = float(min(intervals_sec))
        median_recv_to_fwd_sec: float | None = float(median(intervals_sec))
        no_earlier_receipt = 0
    else:
        min_recv_to_fwd_sec = None
        median_recv_to_fwd_sec = None
        no_earlier_receipt = 1

    # Transaction velocity (non-self anchor transfers per minute, >= 1 min denominator).
    anchor_txs = sorted(
        {tx.transfer_id: tx for tx in (in_txs + out_txs)}.values(),
        key=lambda r: (r.occurred_at, r.transfer_id),
    )
    if anchor_txs:
        span_min = max(
            1.0,
            (anchor_txs[-1].occurred_at - anchor_txs[0].occurred_at).total_seconds() / 60.0,
        )
        tx_velocity_per_min = len(anchor_txs) / span_min
    else:
        tx_velocity_per_min = 0.0

    # Strictly earlier reverse-edge activity (24h) and new-receiver edge count.
    last_edge_time: dict[tuple[str, str], datetime] = {}
    seen_edges_prior: set[tuple[str, str]] = set()
    reverse_edge_count_24h = 0
    new_receiver_edge_count = 0

    # Process safe_txs strictly ordered by occurred_at minute batches (same-time rows cannot
    # establish causal priority over each other, aligned with Charu's Phase E protocol).
    tx_by_minute: dict[datetime, list[NormalizedTransfer]] = defaultdict(list)
    for tx in safe_txs:
        if tx.sender_id == tx.receiver_id:
            continue
        minute_bucket = tx.occurred_at.replace(second=0, microsecond=0)
        tx_by_minute[minute_bucket].append(tx)

    for minute_bucket in sorted(tx_by_minute):
        batch = tx_by_minute[minute_bucket]
        rev_cutoff = minute_bucket - REVERSE_EDGE_WINDOW
        for tx in batch:
            if tx.sender_id in anchor_set or tx.receiver_id in anchor_set:
                rev_prev = last_edge_time.get((tx.receiver_id, tx.sender_id))
                if rev_prev is not None and rev_prev >= rev_cutoff:
                    reverse_edge_count_24h += 1
            if tx.sender_id in anchor_set:
                if (tx.sender_id, tx.receiver_id) not in seen_edges_prior:
                    new_receiver_edge_count += 1
        for tx in batch:
            edge = (tx.sender_id, tx.receiver_id)
            seen_edges_prior.add(edge)
            last_edge_time[edge] = tx.occurred_at

    # 6h count-based in/out ratio (currency-scale safe, aligned with Phase E).
    vel_cutoff = cutoff - VELOCITY_LOOKBACK
    in_6h = sum(1 for tx in in_txs if tx.occurred_at >= vel_cutoff)
    out_6h = sum(1 for tx in out_txs if tx.occurred_at >= vel_cutoff)
    in_to_out_tx_ratio_6h = in_6h / (out_6h + 1.0)

    # Strictly ordered circular flow indicators & bounded 1-2 hop neighborhood stats.
    cycle_count, cycle_truncated = _count_bounded_cycles(anchor_set, outgoing)
    hop1_count, hop2_count, hop_truncated = _bounded_hop_neighbors(anchor_set, undirected)
    hop_search_truncated = 1 if (cycle_truncated or hop_truncated) else 0
    if hop_search_truncated:
        warnings.append(
            f"Bounded graph feature search reached scan limit ({SCAN_LIMIT}); partial coverage."
        )

    # Evidence count counts ONLY visible IDs (future IDs cannot leak into features).
    visible_evidence_ids = {eid for eid in cand.evidence_ids if eid in visible_by_id}

    values: dict[str, float | int | None] = {
        "distinct_incoming_senders": len(distinct_senders),
        "distinct_outgoing_receivers": len(distinct_receivers),
        "incoming_tx_count": len(in_txs),
        "outgoing_tx_count": len(out_txs),
        "forwarding_ratio": forwarding_ratio,
        "has_same_currency_inflow": has_same_currency_inflow,
        "multi_currency_or_unscaled": multi_currency_or_unscaled,
        "min_recv_to_fwd_sec": min_recv_to_fwd_sec,
        "median_recv_to_fwd_sec": median_recv_to_fwd_sec,
        "no_earlier_receipt": no_earlier_receipt,
        "tx_velocity_per_min": tx_velocity_per_min,
        "reverse_edge_count_24h": reverse_edge_count_24h,
        "has_reverse_edge_24h": 1 if reverse_edge_count_24h > 0 else 0,
        "new_receiver_edge_count": new_receiver_edge_count,
        "circular_flow_indicator": 1 if cycle_count > 0 else 0,
        "circular_flow_count": cycle_count,
        "hop1_neighbor_count": hop1_count,
        "hop2_neighbor_count": hop2_count,
        "hop_search_truncated": hop_search_truncated,
        "in_to_out_tx_ratio_6h": in_to_out_tx_ratio_6h,
        "log_max_paid_minor_norm": log_max_paid_minor_norm,
        "paid_to_median_anchor_ratio": paid_to_median_anchor_ratio,
        "evidence_count": len(visible_evidence_ids),
        "anchor_count": len(anchors),
        "hour_of_day_utc": alert_at.hour,
    }

    return CandidateFeatures(
        case_id=cand.case_id,
        first_alert_at=alert_at,
        as_of=cutoff,
        values=values,
        per_currency_ratios=per_currency_ratios,
        warnings=tuple(warnings),
    )


def feature_vector(
    values: dict[str, float | int | None],
    feature_names: Sequence[str] = FEATURE_NAMES,
) -> list[float]:
    """Convert feature mapping to an ordered numeric list, preserving missing values as NaN."""
    validate_feature_names(feature_names)
    out: list[float] = []
    for name in feature_names:
        if name not in values:
            raise KeyError(f"Missing required feature {name!r} in feature dict.")
        val = values[name]
        if val is None:
            out.append(float("nan"))
        elif isinstance(val, bool) or not isinstance(val, (int, float)):
            raise TypeError(f"Feature {name!r} must be int, float, or None; got {type(val).__name__}.")
        else:
            fval = float(val)
            if math.isinf(fval):
                raise ValueError(f"Feature {name!r} must be finite or NaN, got {fval!r}.")
            out.append(fval)
    return out
