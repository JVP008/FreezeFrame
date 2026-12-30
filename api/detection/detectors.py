"""Pure-Python deterministic graph pattern detectors (SRS GR-03, GR-04, GR-05, DET-01).

Detectors implemented:
- Rapid forwarding / relay (two-stage and multi-stage, exact 50-125% ratio in 15-min window)
- Ordered circular transactions (strictly increasing occurred_at, stop at closure, max 6 hops)
- Fan-in and fan-out with merchant-pattern context (never proof of wrongdoing alone)
- Transaction splitting / smurfing (one incoming followed by >=2 smaller outgoing in window)

All monetary sums and forwarding ratio comparisons use exact integers / Fractions
within identical (currency, scale) buckets. Cross-currency or missing-scale sums are
never silently performed.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from fractions import Fraction
from itertools import groupby

from .constants import (
    FAN_IN_MIN_SENDERS,
    FAN_OUT_MIN_RECEIVERS,
    MERCHANT_MIN_SENDERS,
    MERCHANT_SETTLEMENT_RATIO_MAX,
    MERCHANT_SETTLEMENT_RATIO_MIN,
    MULTI_HOP_MAX_HOPS,
    MULTI_HOP_MAX_TRANSFERS,
    RELAY_GLOBAL_BUDGET,
    RELAY_RATIO_MAX,
    RELAY_RATIO_MIN,
    RELAY_SCAN_EDGE_LIMIT,
    RELAY_WINDOW,
    SPLIT_MIN_OUTGOING,
)
from .graph import CurrencyBucket, TransactionMultigraph, TransferEdge


def _format_ratio_pct(ratio: Fraction) -> str:
    pct = ratio * 100
    if pct.denominator == 1:
        return f"{pct.numerator}%"
    return f"{float(pct):.1f}%"


def _credit_ratio(paid_minor: int, total_credit_minor: int) -> Fraction | None:
    if total_credit_minor <= 0:
        return None
    return Fraction(paid_minor, total_credit_minor)


def _in_relay_ratio_bounds(paid_minor: int, total_credit_minor: int) -> bool:
    if total_credit_minor <= 0:
        return False
    # Exact check: 1/2 <= paid / total <= 5/4
    return (
        2 * paid_minor >= total_credit_minor
        and 4 * paid_minor <= 5 * total_credit_minor
    )


@dataclass(frozen=True)
class HopDetail:
    """Exact metrics for a single forwarding hop in a relay chain."""

    transfer_id: str
    sender_id: str
    receiver_id: str
    occurred_at: datetime
    available_at: datetime
    amount_minor: int
    currency: str
    currency_scale: int
    recent_credit_minor: int
    forwarding_ratio_exact: Fraction
    forwarding_ratio_display: str


@dataclass(frozen=True)
class RelayFinding:
    """Two-stage or multi-stage rapid forwarding relay match."""

    first_alert_at: datetime
    stage_count: int
    accounts: tuple[str, ...]
    hop_edges: tuple[TransferEdge, ...]
    hop_details: tuple[HopDetail, ...]
    credit_edges: tuple[TransferEdge, ...]
    currency_bucket: CurrencyBucket
    merchant_context_accounts: tuple[str, ...]
    transfer_ids: tuple[str, ...]


@dataclass(frozen=True)
class RelayDetectionResult:
    findings: tuple[RelayFinding, ...]
    inspected_pairs: int
    truncated: bool
    truncation_reason: str | None
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class CycleFinding:
    """Time-ordered circular transaction cycle (SRS GR-04)."""

    detected_at: datetime
    hop_count: int
    accounts: tuple[str, ...]
    edges: tuple[TransferEdge, ...]
    transfer_ids: tuple[str, ...]
    currency_buckets: tuple[CurrencyBucket | None, ...]


@dataclass(frozen=True)
class CycleDetectionResult:
    findings: tuple[CycleFinding, ...]
    inspected_transfers: int
    max_hops: int
    max_transfers: int
    truncated: bool
    truncation_reason: str | None
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class MerchantContext:
    """Contextual check indicating whether a high fan-in pattern resembles a merchant."""

    merchant_like: bool
    distinct_senders: int
    outgoing_count: int
    distinct_receivers: int
    retained_or_single_settlement: bool
    settlement_ratio_exact: Fraction | None
    explanation: str
    is_proof_of_wrongdoing: bool = False


@dataclass(frozen=True)
class FanInFinding:
    """Contextual fan-in concentration signal (never proof of wrongdoing alone)."""

    account_id: str
    detected_at: datetime
    window_start: datetime
    window_end: datetime
    currency_bucket: CurrencyBucket
    total_received_minor: int
    distinct_senders: tuple[str, ...]
    transfer_ids: tuple[str, ...]
    merchant_context: MerchantContext
    is_proof_of_wrongdoing: bool = False


@dataclass(frozen=True)
class FanOutFinding:
    """Contextual fan-out dispersion signal (never proof of wrongdoing alone)."""

    account_id: str
    detected_at: datetime
    window_start: datetime
    window_end: datetime
    currency_bucket: CurrencyBucket
    total_paid_minor: int
    distinct_receivers: tuple[str, ...]
    transfer_ids: tuple[str, ...]
    explanation: str
    is_proof_of_wrongdoing: bool = False


@dataclass(frozen=True)
class SplitFinding:
    """One incoming transfer followed by multiple smaller outgoing transfers in window."""

    account_id: str
    detected_at: datetime
    incoming_edge: TransferEdge
    outgoing_edges: tuple[TransferEdge, ...]
    currency_bucket: CurrencyBucket
    incoming_minor: int
    total_outgoing_minor: int
    split_ratio_exact: Fraction
    split_ratio_display: str
    transfer_ids: tuple[str, ...]
    explanation: str


def _replay_chain_qualification(
    hops: tuple[TransferEdge, ...],
    incoming_by_bucket: dict[tuple[str, CurrencyBucket], list[TransferEdge]],
    *,
    window: timedelta,
) -> tuple[datetime, list[TransferEdge], dict[str, int]] | None:
    """Replay credit availability strictly so late credits cannot backdate alerts."""
    bucket = hops[0].paid_bucket
    if bucket is None:
        return None
    credits: list[TransferEdge] = []
    seen_credit_ids: set[str] = set()
    for hop in hops:
        for credit in incoming_by_bucket.get((hop.sender_id, bucket), ()):
            if credit.transfer_id in seen_credit_ids:
                continue
            if hop.occurred_at - window <= credit.occurred_at < hop.occurred_at:
                seen_credit_ids.add(credit.transfer_id)
                credits.append(credit)

    earliest = max(hop.available_at for hop in hops)
    totals: dict[str, int] = defaultdict(int)
    observed_credits: list[TransferEdge] = []

    sorted_credits = sorted(credits, key=lambda edge: (edge.available_at, edge.transfer_id))
    for clock, batch in groupby(sorted_credits, key=lambda edge: max(earliest, edge.available_at)):
        for credit in batch:
            totals[credit.receiver_id] += credit.received_minor
            observed_credits.append(credit)
        if all(_in_relay_ratio_bounds(hop.paid_minor, totals[hop.sender_id]) for hop in hops):
            return clock, observed_credits, dict(totals)
    return None


def _build_hop_details(
    hops: tuple[TransferEdge, ...],
    totals: dict[str, int],
) -> tuple[HopDetail, ...]:
    details: list[HopDetail] = []
    for hop in hops:
        bucket = hop.paid_bucket
        assert bucket is not None
        credit_total = totals[hop.sender_id]
        ratio = Fraction(hop.paid_minor, credit_total)
        details.append(
            HopDetail(
                transfer_id=hop.transfer_id,
                sender_id=hop.sender_id,
                receiver_id=hop.receiver_id,
                occurred_at=hop.occurred_at,
                available_at=hop.available_at,
                amount_minor=hop.paid_minor,
                currency=bucket[0],
                currency_scale=bucket[1],
                recent_credit_minor=credit_total,
                forwarding_ratio_exact=ratio,
                forwarding_ratio_display=_format_ratio_pct(ratio),
            )
        )
    return tuple(details)


def detect_relays(
    graph: TransactionMultigraph,
    *,
    window: timedelta = RELAY_WINDOW,
    max_hops: int = MULTI_HOP_MAX_HOPS,
    max_transfers_per_account: int = RELAY_SCAN_EDGE_LIMIT,
    global_budget: int = RELAY_GLOBAL_BUDGET,
) -> RelayDetectionResult:
    """Detect two-stage and multi-stage rapid forwarding relays (SRS DET-01).

    Requires strictly increasing occurred_at between consecutive hops within `window`,
    distinct accounts along the relay chain, identical (currency, scale) with
    paid_minor == received_minor, and exact 50%-125% forwarding ratio at every
    forwarding account.
    """
    if window <= timedelta(0):
        raise ValueError("window must be positive.")
    effective_max_hops = min(max_hops, MULTI_HOP_MAX_HOPS)
    if effective_max_hops < 2:
        raise ValueError("max_hops must be >= 2 for relay detection.")

    warnings: list[str] = []
    incompatible_edges = 0
    edge_cap_accounts: set[str] = set()
    budget_exhausted = False
    hop_cap_hit = False

    incoming_by_bucket: dict[tuple[str, CurrencyBucket], list[TransferEdge]] = defaultdict(list)
    outgoing_by_bucket: dict[tuple[str, CurrencyBucket], list[TransferEdge]] = defaultdict(list)
    usable_edges: list[TransferEdge] = []

    # Process in availability order so per-account scan caps are deterministic and
    # cannot let a future record displace an earlier record.
    for edge in sorted(graph.edges, key=lambda e: (e.available_at, e.occurred_at, e.transfer_id)):
        if edge.is_self_transfer:
            continue
        if not edge.is_conservative_same_amount:
            incompatible_edges += 1
            continue
        bucket = edge.paid_bucket
        assert bucket is not None
        in_list = incoming_by_bucket[(edge.receiver_id, bucket)]
        out_list = outgoing_by_bucket[(edge.sender_id, bucket)]
        if max(len(in_list), len(out_list)) >= max_transfers_per_account:
            edge_cap_accounts.add(edge.sender_id if len(out_list) >= max_transfers_per_account else edge.receiver_id)
            continue
        in_list.append(edge)
        out_list.append(edge)
        usable_edges.append(edge)

    # Sort bucket adjacency by (occurred_at, available_at, transfer_id) for deterministic traversal.
    for edges_list in incoming_by_bucket.values():
        edges_list.sort(key=lambda e: e.sort_key)
    for edges_list in outgoing_by_bucket.values():
        edges_list.sort(key=lambda e: e.sort_key)

    # Precompute quick merchant-context sender sets per (account, bucket).
    senders_by_account: dict[str, set[str]] = defaultdict(set)
    for edge in usable_edges:
        senders_by_account[edge.receiver_id].add(edge.sender_id)

    findings: list[RelayFinding] = []
    seen_hop_tuples: set[tuple[str, ...]] = set()
    budget = global_budget
    inspected_pairs = 0

    for second in sorted(usable_edges, key=lambda e: e.sort_key):
        if budget <= 0:
            budget_exhausted = True
            break
        bucket = second.paid_bucket
        assert bucket is not None
        for first in incoming_by_bucket.get((second.sender_id, bucket), ()):
            inspected_pairs += 1
            budget -= 1
            if budget <= 0:
                budget_exhausted = True
                break
            if len({first.sender_id, second.sender_id, second.receiver_id}) < 3:
                continue
            gap = second.occurred_at - first.occurred_at
            if not (timedelta(0) < gap <= window):
                continue

            budget -= (
                len(incoming_by_bucket.get((first.sender_id, bucket), ()))
                + len(incoming_by_bucket.get((second.sender_id, bucket), ()))
            )
            if budget < 0:
                budget_exhausted = True
                break

            two_stage = (first, second)
            result = _replay_chain_qualification(two_stage, incoming_by_bucket, window=window)
            if result is None:
                continue

            clock, credits, totals = result
            hop_ids = (first.transfer_id, second.transfer_id)
            if hop_ids not in seen_hop_tuples:
                seen_hop_tuples.add(hop_ids)
                merchant_accts = tuple(
                    sorted(
                        acct
                        for acct in (first.sender_id, second.sender_id)
                        if len(senders_by_account[acct]) >= MERCHANT_MIN_SENDERS
                    )
                )
                all_ids = tuple(
                    sorted(
                        {e.transfer_id for e in credits} | {first.transfer_id, second.transfer_id},
                        key=lambda tid: (graph.edge_by_id(tid).occurred_at, graph.edge_by_id(tid).available_at, tid),  # type: ignore[union-attr]
                    )
                )
                findings.append(
                    RelayFinding(
                        first_alert_at=clock,
                        stage_count=2,
                        accounts=(first.sender_id, second.sender_id, second.receiver_id),
                        hop_edges=two_stage,
                        hop_details=_build_hop_details(two_stage, totals),
                        credit_edges=tuple(sorted(credits, key=lambda e: e.sort_key)),
                        currency_bucket=bucket,
                        merchant_context_accounts=merchant_accts,
                        transfer_ids=all_ids,
                    )
                )

            # Extend qualifying two-stage relay to multi-stage chains (up to effective_max_hops).
            stack: list[tuple[TransferEdge, ...]] = [two_stage]
            while stack and budget > 0:
                chain = stack.pop()
                last_hop = chain[-1]
                chain_accounts = {chain[0].sender_id} | {h.receiver_id for h in chain}
                for next_edge in outgoing_by_bucket.get((last_hop.receiver_id, bucket), ()):
                    budget -= 1
                    if budget <= 0:
                        budget_exhausted = True
                        break
                    if next_edge.receiver_id in chain_accounts:
                        continue
                    next_gap = next_edge.occurred_at - last_hop.occurred_at
                    if not (timedelta(0) < next_gap <= window):
                        continue
                    if len(chain) >= effective_max_hops:
                        hop_cap_hit = True
                        continue
                    ext_chain = chain + (next_edge,)
                    ext_res = _replay_chain_qualification(
                        ext_chain, incoming_by_bucket, window=window
                    )
                    if ext_res is None:
                        continue
                    ext_clock, ext_credits, ext_totals = ext_res
                    ext_hop_ids = tuple(h.transfer_id for h in ext_chain)
                    if ext_hop_ids not in seen_hop_tuples:
                        seen_hop_tuples.add(ext_hop_ids)
                        ext_accts = (ext_chain[0].sender_id,) + tuple(
                            h.receiver_id for h in ext_chain
                        )
                        ext_merchant_accts = tuple(
                            sorted(
                                acct
                                for acct in ext_accts[:-1]
                                if len(senders_by_account[acct]) >= MERCHANT_MIN_SENDERS
                            )
                        )
                        ext_all_ids = tuple(
                            sorted(
                                {e.transfer_id for e in ext_credits} | set(ext_hop_ids),
                                key=lambda tid: (graph.edge_by_id(tid).occurred_at, graph.edge_by_id(tid).available_at, tid),  # type: ignore[union-attr]
                            )
                        )
                        findings.append(
                            RelayFinding(
                                first_alert_at=ext_clock,
                                stage_count=len(ext_chain),
                                accounts=ext_accts,
                                hop_edges=ext_chain,
                                hop_details=_build_hop_details(ext_chain, ext_totals),
                                credit_edges=tuple(sorted(ext_credits, key=lambda e: e.sort_key)),
                                currency_bucket=bucket,
                                merchant_context_accounts=ext_merchant_accts,
                                transfer_ids=ext_all_ids,
                            )
                        )
                    stack.append(ext_chain)

    findings.sort(
        key=lambda f: (
            f.first_alert_at,
            f.stage_count,
            tuple(h.transfer_id for h in f.hop_edges),
        )
    )

    trunc_reasons: list[str] = []
    if edge_cap_accounts:
        trunc_reasons.append(
            f"per_account_scan_limit:{max_transfers_per_account}({len(edge_cap_accounts)} accounts)"
        )
        warnings.append(
            f"Relay scan hit per-account limit ({max_transfers_per_account}) on "
            f"{', '.join(sorted(edge_cap_accounts)[:5])}. Coverage is partial."
        )
    if budget_exhausted:
        trunc_reasons.append(f"global_budget_exhausted:{global_budget}")
        warnings.append("Relay scan hit global search budget. Coverage is partial.")
    if hop_cap_hit:
        trunc_reasons.append(f"max_hops_reached:{effective_max_hops}")
        warnings.append(
            f"Multi-stage relay extension stopped at the {effective_max_hops}-hop cap."
        )
    if incompatible_edges:
        warnings.append(
            f"Skipped {incompatible_edges} transfer(s) in relay ratio check due to "
            "incompatible currency, missing scale, or paid_minor != received_minor."
        )

    return RelayDetectionResult(
        findings=tuple(findings),
        inspected_pairs=inspected_pairs,
        truncated=bool(trunc_reasons),
        truncation_reason="; ".join(trunc_reasons) if trunc_reasons else None,
        warnings=tuple(warnings),
    )


def _canonicalize_cycle(edges: tuple[TransferEdge, ...]) -> tuple[TransferEdge, ...]:
    """Rotate a cycle to start at the lexicographically smallest transfer_id."""
    min_idx = min(range(len(edges)), key=lambda i: edges[i].transfer_id)
    return edges[min_idx:] + edges[:min_idx]


def detect_ordered_cycles(
    graph: TransactionMultigraph,
    *,
    max_hops: int = MULTI_HOP_MAX_HOPS,
    max_transfers_per_start: int = MULTI_HOP_MAX_TRANSFERS,
    window: timedelta | None = None,
) -> CycleDetectionResult:
    """Detect strictly time-ordered directed cycles returning to start (SRS GR-04).

    - Every consecutive edge must satisfy `next.occurred_at > prev.occurred_at`
      (tied or backward-time edges are strictly rejected).
    - Branch stops immediately upon returning to the start account.
    - Strictly bounded by `max_hops <= 6` and `max_transfers_per_start <= 200`.
    """
    if max_hops < 2:
        raise ValueError("max_hops must be >= 2 for cycle detection.")
    if max_transfers_per_start < 1:
        raise ValueError("max_transfers_per_start must be >= 1.")

    effective_hops = min(max_hops, MULTI_HOP_MAX_HOPS)
    effective_transfers = min(max_transfers_per_start, MULTI_HOP_MAX_TRANSFERS)
    warnings: list[str] = []
    if max_hops > MULTI_HOP_MAX_HOPS:
        warnings.append(
            f"Requested cycle max_hops={max_hops} clamped to strict cap {MULTI_HOP_MAX_HOPS}."
        )
    if max_transfers_per_start > MULTI_HOP_MAX_TRANSFERS:
        warnings.append(
            f"Requested cycle max_transfers_per_start={max_transfers_per_start} "
            f"clamped to strict cap {MULTI_HOP_MAX_TRANSFERS}."
        )

    cycles_by_key: dict[tuple[str, ...], CycleFinding] = {}
    trunc_reasons: list[str] = []
    total_inspected = 0

    for start in graph.accounts:
        inspected_from_start = 0
        hit_hop_cap = False
        hit_transfer_cap = False
        # DFS stack of (current_account, path_accounts, path_edges)
        stack: list[tuple[str, tuple[str, ...], tuple[TransferEdge, ...]]] = [
            (start, (start,), ())
        ]

        while stack:
            current, path_accounts, path_edges = stack.pop()
            depth = len(path_edges)
            last_edge = path_edges[-1] if path_edges else None
            outgoing = graph.outgoing(current, include_self_loops=False)

            for edge in outgoing:
                if depth >= effective_hops:
                    if last_edge is not None and edge.occurred_at > last_edge.occurred_at:
                        if window is None or (edge.occurred_at - last_edge.occurred_at) <= window:
                            hit_hop_cap = True
                    continue

                if inspected_from_start >= effective_transfers:
                    hit_transfer_cap = True
                    break

                inspected_from_start += 1

                if last_edge is not None:
                    delta = edge.occurred_at - last_edge.occurred_at
                    if delta <= timedelta(0):
                        # Reject backward or tied timestamps (SRS GR-04).
                        continue
                    if window is not None and delta > window:
                        continue

                if edge.receiver_id == start and depth >= 1:
                    # Ordered cycle closed! Stop expanding this branch.
                    cycle_edges = path_edges + (edge,)
                    canon = _canonicalize_cycle(cycle_edges)
                    key = tuple(e.transfer_id for e in canon)
                    if key not in cycles_by_key:
                        cycle_accounts = tuple(e.sender_id for e in cycle_edges) + (start,)
                        detected_at = max(e.available_at for e in cycle_edges)
                        buckets = tuple(
                            sorted(
                                {e.paid_bucket for e in cycle_edges}
                                | {e.received_bucket for e in cycle_edges},
                                key=lambda b: ("" if b is None else b[0], -1 if b is None else b[1]),
                            )
                        )
                        cycles_by_key[key] = CycleFinding(
                            detected_at=detected_at,
                            hop_count=len(cycle_edges),
                            accounts=cycle_accounts,
                            edges=cycle_edges,
                            transfer_ids=tuple(e.transfer_id for e in cycle_edges),
                            currency_buckets=buckets,
                        )
                    continue

                if edge.receiver_id in path_accounts:
                    # Non-start repeat; skip to keep simple cycles only.
                    continue

                # Do NOT prune `edge.receiver_id < start`: strictly time-ordered cycles
                # have a unique chronological starting vertex which may not be the
                # lexicographically smallest account ID. `cycles_by_key` +
                # `_canonicalize_cycle` deduplicate rotations safely.
                stack.append(
                    (edge.receiver_id, path_accounts + (edge.receiver_id,), path_edges + (edge,))
                )

            if hit_transfer_cap:
                break

        total_inspected += inspected_from_start
        if hit_hop_cap:
            trunc_reasons.append(f"{start}: max_hops_reached:{effective_hops}")
            warnings.append(
                f"Cycle search from {start} stopped at the {effective_hops}-hop cap."
            )
        if hit_transfer_cap:
            trunc_reasons.append(f"{start}: max_transfers_reached:{effective_transfers}")
            warnings.append(
                f"Cycle search from {start} stopped after inspecting "
                f"{effective_transfers} transfers."
            )

    findings = tuple(
        sorted(
            cycles_by_key.values(),
            key=lambda c: (c.detected_at, c.hop_count, c.transfer_ids),
        )
    )
    return CycleDetectionResult(
        findings=findings,
        inspected_transfers=total_inspected,
        max_hops=effective_hops,
        max_transfers=effective_transfers,
        truncated=bool(trunc_reasons),
        truncation_reason="; ".join(trunc_reasons) if trunc_reasons else None,
        warnings=tuple(warnings),
    )


def assess_merchant_context(
    graph: TransactionMultigraph,
    account_id: str,
    bucket: CurrencyBucket,
    window_end: datetime,
    window: timedelta,
    total_received_minor: int,
    distinct_sender_count: int,
) -> MerchantContext:
    """Assess whether an account's activity in `graph` resembles a merchant pattern."""
    window_start = window_end - window
    outgoing = [
        e
        for e in graph.outgoing(account_id, include_self_loops=False)
        if e.paid_bucket == bucket and window_start <= e.occurred_at <= window_end + window
    ]
    distinct_receivers = len({e.receiver_id for e in outgoing})
    outgoing_count = len(outgoing)
    total_out = sum(e.paid_minor for e in outgoing)
    ratio = _credit_ratio(total_out, total_received_minor) if outgoing_count > 0 else None

    retained = outgoing_count == 0
    single_settlement = (
        distinct_receivers == 1
        and ratio is not None
        and MERCHANT_SETTLEMENT_RATIO_MIN <= ratio <= MERCHANT_SETTLEMENT_RATIO_MAX
    )
    merchant_like = (
        distinct_sender_count >= MERCHANT_MIN_SENDERS and (retained or single_settlement)
    )

    if retained:
        explanation = (
            f"{account_id} received from {distinct_sender_count} distinct senders and retained "
            "receipts in this window (no same-currency outgoing transfer). "
            "Consistent with a merchant or collection account; fan-in alone is not proof of wrongdoing."
        )
    elif single_settlement and ratio is not None:
        explanation = (
            f"{account_id} received from {distinct_sender_count} distinct senders and made "
            f"{outgoing_count} settlement-like payout(s) to 1 recipient ({_format_ratio_pct(ratio)} of receipts). "
            "A merchant or payment processor settling receipts looks identical; verify counterparty records."
        )
    else:
        explanation = (
            f"{account_id} received from {distinct_sender_count} distinct senders and paid "
            f"{distinct_receivers} distinct recipient(s). Fan-in alone is never proof of wrongdoing; "
            "check whether receipts correspond to legitimate orders, payroll, or household activity."
        )

    return MerchantContext(
        merchant_like=merchant_like,
        distinct_senders=distinct_sender_count,
        outgoing_count=outgoing_count,
        distinct_receivers=distinct_receivers,
        retained_or_single_settlement=retained or single_settlement,
        settlement_ratio_exact=ratio,
        explanation=explanation,
        is_proof_of_wrongdoing=False,
    )


def detect_fan_in(
    graph: TransactionMultigraph,
    *,
    window: timedelta = RELAY_WINDOW,
    min_senders: int = FAN_IN_MIN_SENDERS,
) -> tuple[FanInFinding, ...]:
    """Detect high fan-in accounts per (account, currency, scale) with merchant context."""
    if window <= timedelta(0):
        raise ValueError("window must be positive.")
    if min_senders < 2:
        raise ValueError("min_senders must be >= 2.")

    findings: list[FanInFinding] = []
    for account_id in graph.accounts:
        by_bucket: dict[CurrencyBucket, list[TransferEdge]] = defaultdict(list)
        for edge in graph.incoming(account_id, include_self_loops=False):
            if edge.received_bucket is not None:
                by_bucket[edge.received_bucket].append(edge)

        for bucket in sorted(by_bucket):
            edges = by_bucket[bucket]
            # Use sliding window anchored at each edge's occurred_at, keeping the
            # earliest qualifying window per distinct sender set (maximal within same cluster).
            best_window: FanInFinding | None = None
            left = 0
            for right in range(len(edges)):
                while edges[right].occurred_at - edges[left].occurred_at > window:
                    left += 1
                slice_edges = edges[left : right + 1]
                senders = tuple(sorted({e.sender_id for e in slice_edges}))
                if len(senders) < min_senders:
                    continue
                total_received = sum(e.received_minor for e in slice_edges)
                detected_at = max(e.available_at for e in slice_edges)
                ctx = assess_merchant_context(
                    graph,
                    account_id,
                    bucket,
                    edges[right].occurred_at,
                    window,
                    total_received,
                    len(senders),
                )
                candidate = FanInFinding(
                    account_id=account_id,
                    detected_at=detected_at,
                    window_start=slice_edges[0].occurred_at,
                    window_end=edges[right].occurred_at,
                    currency_bucket=bucket,
                    total_received_minor=total_received,
                    distinct_senders=senders,
                    transfer_ids=tuple(e.transfer_id for e in slice_edges),
                    merchant_context=ctx,
                    is_proof_of_wrongdoing=False,
                )
                if best_window is None or len(candidate.distinct_senders) > len(best_window.distinct_senders):
                    best_window = candidate
            if best_window is not None:
                findings.append(best_window)

    findings.sort(key=lambda f: (f.detected_at, -len(f.distinct_senders), f.account_id, f.currency_bucket))
    return tuple(findings)


def detect_fan_out(
    graph: TransactionMultigraph,
    *,
    window: timedelta = RELAY_WINDOW,
    min_receivers: int = FAN_OUT_MIN_RECEIVERS,
) -> tuple[FanOutFinding, ...]:
    """Detect high fan-out accounts per (account, currency, scale) with context caveat."""
    if window <= timedelta(0):
        raise ValueError("window must be positive.")
    if min_receivers < 2:
        raise ValueError("min_receivers must be >= 2.")

    findings: list[FanOutFinding] = []
    for account_id in graph.accounts:
        by_bucket: dict[CurrencyBucket, list[TransferEdge]] = defaultdict(list)
        for edge in graph.outgoing(account_id, include_self_loops=False):
            if edge.paid_bucket is not None:
                by_bucket[edge.paid_bucket].append(edge)

        for bucket in sorted(by_bucket):
            edges = by_bucket[bucket]
            best_window: FanOutFinding | None = None
            left = 0
            for right in range(len(edges)):
                while edges[right].occurred_at - edges[left].occurred_at > window:
                    left += 1
                slice_edges = edges[left : right + 1]
                receivers = tuple(sorted({e.receiver_id for e in slice_edges}))
                if len(receivers) < min_receivers:
                    continue
                total_paid = sum(e.paid_minor for e in slice_edges)
                detected_at = max(e.available_at for e in slice_edges)
                explanation = (
                    f"{account_id} sent funds to {len(receivers)} distinct recipients within "
                    f"{int(window.total_seconds() // 60)} min. Fan-out alone is not proof of "
                    "wrongdoing; payroll, refunds, or vendor batches can produce this pattern."
                )
                candidate = FanOutFinding(
                    account_id=account_id,
                    detected_at=detected_at,
                    window_start=slice_edges[0].occurred_at,
                    window_end=edges[right].occurred_at,
                    currency_bucket=bucket,
                    total_paid_minor=total_paid,
                    distinct_receivers=receivers,
                    transfer_ids=tuple(e.transfer_id for e in slice_edges),
                    explanation=explanation,
                    is_proof_of_wrongdoing=False,
                )
                if best_window is None or len(candidate.distinct_receivers) > len(best_window.distinct_receivers):
                    best_window = candidate
            if best_window is not None:
                findings.append(best_window)

    findings.sort(key=lambda f: (f.detected_at, -len(f.distinct_receivers), f.account_id, f.currency_bucket))
    return tuple(findings)


def detect_splits(
    graph: TransactionMultigraph,
    *,
    window: timedelta = RELAY_WINDOW,
    min_outgoing: int = SPLIT_MIN_OUTGOING,
    min_ratio: Fraction = RELAY_RATIO_MIN,
    max_ratio: Fraction = RELAY_RATIO_MAX,
) -> tuple[SplitFinding, ...]:
    """Detect transaction splitting / smurfing (one incoming -> >=2 smaller outgoing in window).

    Strictly compares same (currency, scale) integer minor units and requires every
    outgoing transfer to occur strictly AFTER the incoming transfer within `window`.
    """
    if window <= timedelta(0):
        raise ValueError("window must be positive.")
    if min_outgoing < 2:
        raise ValueError("min_outgoing must be >= 2.")

    findings: list[SplitFinding] = []
    for account_id in graph.accounts:
        incoming_edges = graph.incoming(account_id, include_self_loops=False)
        outgoing_edges = graph.outgoing(account_id, include_self_loops=False)
        if not incoming_edges or len(outgoing_edges) < min_outgoing:
            continue

        for inc in incoming_edges:
            bucket = inc.received_bucket
            if bucket is None:
                continue
            candidates = [
                out
                for out in outgoing_edges
                if out.paid_bucket == bucket
                and timedelta(0) < (out.occurred_at - inc.occurred_at) <= window
                and out.paid_minor < inc.received_minor
            ]
            if len(candidates) < min_outgoing:
                continue
            total_out = sum(out.paid_minor for out in candidates)
            ratio = Fraction(total_out, inc.received_minor)
            if not (min_ratio <= ratio <= max_ratio):
                continue
            involved = (inc,) + tuple(candidates)
            detected_at = max(e.available_at for e in involved)
            ratio_display = _format_ratio_pct(ratio)
            explanation = (
                f"{account_id} received {inc.received_minor} {bucket[0]} minor units in "
                f"{inc.transfer_id} and split it into {len(candidates)} smaller outgoing "
                f"transfer(s) totaling {total_out} ({ratio_display}) within "
                f"{int(window.total_seconds() // 60)} min. Refunds, vendor payouts, or "
                "payroll batches can look similar; verify counterparties."
            )
            findings.append(
                SplitFinding(
                    account_id=account_id,
                    detected_at=detected_at,
                    incoming_edge=inc,
                    outgoing_edges=tuple(candidates),
                    currency_bucket=bucket,
                    incoming_minor=inc.received_minor,
                    total_outgoing_minor=total_out,
                    split_ratio_exact=ratio,
                    split_ratio_display=ratio_display,
                    transfer_ids=(inc.transfer_id,) + tuple(out.transfer_id for out in candidates),
                    explanation=explanation,
                )
            )

    findings.sort(key=lambda f: (f.detected_at, f.account_id, f.incoming_edge.transfer_id))
    return tuple(findings)
