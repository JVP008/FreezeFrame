"""Bounded multi-hop directed path tracing (SRS GR-05).

Strict caps per starting account:
- max_hops <= 6
- max_transfers <= 200

Traversal order is fully deterministic (sorted outgoing edges by
`(occurred_at, available_at, transfer_id)`), and every parallel transfer edge
is inspected separately and counted against `max_transfers`.
"""

from collections import deque
from dataclasses import dataclass
from datetime import timedelta

from .constants import MULTI_HOP_MAX_HOPS, MULTI_HOP_MAX_TRANSFERS
from .graph import TransactionMultigraph, TransferEdge


@dataclass(frozen=True)
class MultiHopPath:
    """Single clickable ordered trail starting from `start_account`."""

    start_account: str
    end_account: str
    hop_count: int
    accounts: tuple[str, ...]
    transfer_ids: tuple[str, ...]
    edges: tuple[TransferEdge, ...]


@dataclass(frozen=True)
class MultiHopTrace:
    """Result of bounded multi-hop tracing from a single starting account."""

    start_account: str
    paths: tuple[MultiHopPath, ...]
    shortest_hops: dict[str, int]
    shortest_paths: dict[str, tuple[str, ...]]
    inspected_transfers: int
    max_hops: int
    max_transfers: int
    truncated: bool
    truncation_reason: str | None
    warnings: tuple[str, ...]


def _resolve_caps(max_hops: int, max_transfers: int) -> tuple[int, int, list[str]]:
    if isinstance(max_hops, bool) or not isinstance(max_hops, int) or max_hops < 1:
        raise ValueError("max_hops must be a positive integer.")
    if isinstance(max_transfers, bool) or not isinstance(max_transfers, int) or max_transfers < 1:
        raise ValueError("max_transfers must be a positive integer.")
    clamp_warnings: list[str] = []
    effective_hops = max_hops
    effective_transfers = max_transfers
    if max_hops > MULTI_HOP_MAX_HOPS:
        effective_hops = MULTI_HOP_MAX_HOPS
        clamp_warnings.append(
            f"Requested max_hops={max_hops} clamped to strict SRS cap {MULTI_HOP_MAX_HOPS}."
        )
    if max_transfers > MULTI_HOP_MAX_TRANSFERS:
        effective_transfers = MULTI_HOP_MAX_TRANSFERS
        clamp_warnings.append(
            f"Requested max_transfers={max_transfers} clamped to strict SRS cap {MULTI_HOP_MAX_TRANSFERS}."
        )
    return effective_hops, effective_transfers, clamp_warnings


def trace_multi_hop(
    graph: TransactionMultigraph,
    start_account: str,
    *,
    max_hops: int = MULTI_HOP_MAX_HOPS,
    max_transfers: int = MULTI_HOP_MAX_TRANSFERS,
    require_strictly_increasing_time: bool = True,
    window: timedelta | None = None,
    include_return_to_start: bool = False,
) -> MultiHopTrace:
    """Trace directed paths from `start_account` using BFS under strict SRS GR-05 caps.

    - Strictly stops expanding beyond `effective_hops` (at most 6).
    - Strictly stops inspecting edges after `effective_transfers` (at most 200).
    - Sets `truncated=True` and a clear `truncation_reason` whenever either bound
      prevents further exploration.
    - When `require_strictly_increasing_time=True`, every next edge must satisfy
      `next.occurred_at > prev.occurred_at` (and `<= prev.occurred_at + window` if `window` is set).
    - Optionally record a time-ordered return to the start as a terminal step.
      Such a step uses the same hop and inspection budgets as any other edge.
    """
    effective_hops, effective_transfers, warnings = _resolve_caps(max_hops, max_transfers)
    if window is not None and window <= timedelta(0):
        raise ValueError("window must be positive when provided.")

    shortest_hops: dict[str, int] = {start_account: 0}
    shortest_paths: dict[str, tuple[str, ...]] = {start_account: ()}
    paths: list[MultiHopPath] = []
    inspected = 0
    truncated_hops = False
    truncated_transfers = False
    visited_states: set[tuple[str, int, str]] = set()

    # Queue items: (current_account, accounts_tuple, edges_tuple)
    queue: deque[tuple[str, tuple[str, ...], tuple[TransferEdge, ...]]] = deque(
        [(start_account, (start_account,), ())]
    )

    while queue:
        current, path_accounts, path_edges = queue.popleft()
        hop_depth = len(path_edges)
        last_edge = path_edges[-1] if path_edges else None

        outgoing = graph.outgoing(current, include_self_loops=False)
        # A final return is allowed only to the original anchor. Apply the
        # same rule when deciding whether the hop cap truncated the trace.
        excluded = path_accounts[1:] if include_return_to_start else path_accounts
        for edge in outgoing:
            if hop_depth >= effective_hops:
                # Only report hop truncation when an eligible continuing edge actually exists.
                if _is_valid_continuation(
                    edge,
                    last_edge=last_edge,
                    path_accounts=excluded,
                    require_strictly_increasing_time=require_strictly_increasing_time,
                    window=window,
                ):
                    truncated_hops = True
                    break
                continue

            if inspected >= effective_transfers:
                truncated_transfers = True
                break

            inspected += 1

            if not _is_valid_continuation(
                edge,
                last_edge=last_edge,
                path_accounts=excluded,
                require_strictly_increasing_time=require_strictly_increasing_time,
                window=window,
            ):
                continue

            next_account = edge.receiver_id
            next_hop = hop_depth + 1
            # Deduplicate identical (account, depth, last_transfer_id) exploration states
            # while still recording every valid simple edge arrival.
            new_accounts = path_accounts + (next_account,)
            new_edges = path_edges + (edge,)
            new_transfer_ids = tuple(e.transfer_id for e in new_edges)

            paths.append(
                MultiHopPath(
                    start_account=start_account,
                    end_account=next_account,
                    hop_count=next_hop,
                    accounts=new_accounts,
                    transfer_ids=new_transfer_ids,
                    edges=new_edges,
                )
            )

            if next_account == start_account:
                continue  # Close this path without expanding the anchor again.

            prev_best = shortest_hops.get(next_account)
            if prev_best is None or next_hop < prev_best:
                shortest_hops[next_account] = next_hop
                shortest_paths[next_account] = new_transfer_ids

            state_key = (next_account, next_hop, edge.transfer_id)
            if state_key not in visited_states:
                visited_states.add(state_key)
                queue.append((next_account, new_accounts, new_edges))

        if truncated_transfers:
            break

    reasons: list[str] = []
    if truncated_hops:
        reasons.append(f"max_hops_reached:{effective_hops}")
        warnings.append(
            f"Multi-hop trace from {start_account} stopped at the {effective_hops}-hop cap; "
            "deeper transfers exist."
        )
    if truncated_transfers:
        reasons.append(f"max_transfers_reached:{effective_transfers}")
        warnings.append(
            f"Multi-hop trace from {start_account} stopped after inspecting "
            f"{effective_transfers} transfers; additional edges were not explored."
        )

    truncated = bool(reasons)
    truncation_reason = "; ".join(reasons) if reasons else None

    return MultiHopTrace(
        start_account=start_account,
        paths=tuple(paths),
        shortest_hops=dict(sorted(shortest_hops.items())),
        shortest_paths=dict(sorted(shortest_paths.items())),
        inspected_transfers=inspected,
        max_hops=effective_hops,
        max_transfers=effective_transfers,
        truncated=truncated,
        truncation_reason=truncation_reason,
        warnings=tuple(warnings),
    )


def _is_valid_continuation(
    edge: TransferEdge,
    *,
    last_edge: TransferEdge | None,
    path_accounts: tuple[str, ...],
    require_strictly_increasing_time: bool,
    window: timedelta | None,
) -> bool:
    if edge.is_self_transfer:
        return False
    if edge.receiver_id in path_accounts:
        return False
    if last_edge is not None:
        delta = edge.occurred_at - last_edge.occurred_at
        if require_strictly_increasing_time and delta <= timedelta(0):
            return False
        if not require_strictly_increasing_time and delta < timedelta(0):
            return False
        if window is not None and delta > window:
            return False
    return True
