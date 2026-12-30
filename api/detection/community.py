"""Deterministic pure-Python seeded Louvain community detection (SRS GR-02).

Runs standard two-phase Louvain modularity optimization on the undirected
projection weighted by visible non-self payment counts. Directed evidence in the
underlying TransactionMultigraph is never altered or collapsed. Community
membership alone never merges cases or establishes wrongdoing.
"""

import math
import random
from collections import defaultdict
from dataclasses import dataclass

from .constants import (
    DEFAULT_LOUVAIN_MAX_LEVELS,
    DEFAULT_LOUVAIN_MAX_PASSES,
    DEFAULT_LOUVAIN_SEED,
)
from .graph import TransactionMultigraph

_TOL = 1e-12


@dataclass(frozen=True)
class CommunityResult:
    """Deterministic community partition and modularity score."""

    memberships: dict[str, str]
    communities: dict[str, tuple[str, ...]]
    modularity: float
    seed: int
    total_weight: int
    num_levels: int
    warnings: tuple[str, ...]


def _compute_modularity(
    adj: dict[str, dict[str, float]],
    degrees: dict[str, float],
    partition: dict[str, int],
    two_m: float,
) -> float:
    if two_m <= 0.0:
        return 0.0
    comm_internal: dict[int, float] = defaultdict(float)
    comm_degree: dict[int, float] = defaultdict(float)
    for node, comm in partition.items():
        comm_degree[comm] += degrees[node]
        neighbors = adj[node]
        for nbr, weight in neighbors.items():
            if partition[nbr] == comm:
                comm_internal[comm] += weight
    terms = [
        (comm_internal[c] / two_m) - (comm_degree[c] / two_m) ** 2
        for c in sorted(comm_degree)
    ]
    return math.fsum(terms)


def _local_move_phase(
    nodes: list[str],
    adj: dict[str, dict[str, float]],
    degrees: dict[str, float],
    two_m: float,
    rng: random.Random,
    max_passes: int,
) -> tuple[dict[str, int], bool]:
    # Initial singleton assignment in sorted node order.
    partition: dict[str, int] = {node: idx for idx, node in enumerate(nodes)}
    comm_tot: dict[int, float] = {idx: degrees[node] for idx, node in enumerate(nodes)}
    any_moved = False

    for _ in range(max_passes):
        moved_this_pass = False
        visit_order = list(nodes)
        rng.shuffle(visit_order)

        for node in visit_order:
            k_i = degrees[node]
            if k_i <= 0.0:
                continue
            current_comm = partition[node]
            self_loop = adj[node].get(node, 0.0)

            # Accumulate edge weight from node to each neighboring community.
            comm_weights: dict[int, float] = defaultdict(float)
            for nbr, weight in adj[node].items():
                if nbr == node:
                    continue
                comm_weights[partition[nbr]] += weight

            # Remove node from its current community.
            comm_tot[current_comm] -= k_i
            k_i_in_current = comm_weights.get(current_comm, 0.0)
            loss = k_i_in_current - (comm_tot[current_comm] * k_i) / two_m

            best_comm = current_comm
            best_gain = 0.0

            # Evaluate candidate communities in deterministic sorted order.
            for cand_comm in sorted(comm_weights):
                if cand_comm == current_comm:
                    continue
                k_i_in_cand = comm_weights[cand_comm]
                delta_q = (k_i_in_cand - (comm_tot[cand_comm] * k_i) / two_m) - loss
                # Require strict improvement above tolerance; tie-break by smallest community ID.
                if delta_q > best_gain + _TOL or (
                    abs(delta_q - best_gain) <= _TOL and delta_q > _TOL and cand_comm < best_comm
                ):
                    best_gain = delta_q
                    best_comm = cand_comm

            # Re-insert node into best community.
            partition[node] = best_comm
            comm_tot[best_comm] += k_i
            if best_comm != current_comm:
                moved_this_pass = True
                any_moved = True
            _ = self_loop  # self-loops cancel identically in modularity gain delta.

        if not moved_this_pass:
            break

    return partition, any_moved


def _aggregate_graph(
    adj: dict[str, dict[str, float]],
    partition: dict[str, int],
) -> tuple[list[str], dict[str, dict[str, float]], dict[str, float], dict[int, str]]:
    comm_ids = sorted(set(partition.values()))
    comm_to_super = {cid: f"s{idx}" for idx, cid in enumerate(comm_ids)}
    super_nodes = [comm_to_super[cid] for cid in comm_ids]
    super_adj: dict[str, dict[str, float]] = {sn: defaultdict(float) for sn in super_nodes}

    for u, neighbors in adj.items():
        su = comm_to_super[partition[u]]
        for v, weight in neighbors.items():
            sv = comm_to_super[partition[v]]
            super_adj[su][sv] += weight

    final_adj: dict[str, dict[str, float]] = {
        sn: dict(sorted(nbrs.items())) for sn, nbrs in super_adj.items()
    }
    degrees: dict[str, float] = {}
    for sn in super_nodes:
        # Standard convention: self-loop weight stored once on diagonal already equals 2*internal_edges
        # when built from undirected symmetric adjacency.
        degrees[sn] = math.fsum(final_adj[sn].values())
    return super_nodes, final_adj, degrees, comm_to_super


def detect_communities(
    graph: TransactionMultigraph,
    *,
    seed: int = DEFAULT_LOUVAIN_SEED,
    max_passes: int = DEFAULT_LOUVAIN_MAX_PASSES,
    max_levels: int = DEFAULT_LOUVAIN_MAX_LEVELS,
) -> CommunityResult:
    """Run deterministic seeded Louvain on payment-count-weighted undirected projection."""
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError("seed must be an integer.")
    if max_passes < 1 or max_levels < 1:
        raise ValueError("max_passes and max_levels must be positive integers.")

    weights = graph.undirected_projection_weights()
    total_weight = sum(weights.values())
    accounts = list(graph.accounts)
    warnings: list[str] = [
        "Communities are computed on an undirected payment-count projection; "
        "directed transfer evidence remains intact. Membership alone cannot merge cases."
    ]

    if not accounts:
        return CommunityResult(
            memberships={},
            communities={},
            modularity=0.0,
            seed=seed,
            total_weight=0,
            num_levels=0,
            warnings=tuple(warnings),
        )

    if total_weight == 0:
        # Only isolated accounts / self-transfers.
        communities = {f"comm-{idx:03d}": (acct,) for idx, acct in enumerate(accounts, 1)}
        memberships = {acct: cid for cid, members in communities.items() for acct in members}
        return CommunityResult(
            memberships=memberships,
            communities=communities,
            modularity=0.0,
            seed=seed,
            total_weight=0,
            num_levels=0,
            warnings=tuple(warnings),
        )

    # Build symmetric adjacency matrix at level 0.
    base_adj: dict[str, dict[str, float]] = {acct: {} for acct in accounts}
    for (u, v), w in weights.items():
        fw = float(w)
        base_adj[u][v] = base_adj[u].get(v, 0.0) + fw
        base_adj[v][u] = base_adj[v].get(u, 0.0) + fw
    base_degrees: dict[str, float] = {
        acct: math.fsum(base_adj[acct].values()) for acct in accounts
    }
    two_m = float(2 * total_weight)

    rng = random.Random(seed)
    cur_nodes = list(accounts)
    cur_adj = base_adj
    cur_degrees = base_degrees

    # Map original account -> current super-node.
    node_to_super: dict[str, str] = {acct: acct for acct in accounts}
    num_levels = 0

    for _ in range(max_levels):
        partition, moved = _local_move_phase(
            cur_nodes, cur_adj, cur_degrees, two_m, rng, max_passes
        )
        num_levels += 1
        distinct = len(set(partition.values()))
        if not moved or distinct == len(cur_nodes):
            # Finalize partition mapping directly onto original accounts.
            final_raw = {acct: partition[node_to_super[acct]] for acct in accounts}
            break
        next_nodes, next_adj, next_degrees, comm_to_super = _aggregate_graph(cur_adj, partition)
        node_to_super = {
            acct: comm_to_super[partition[node_to_super[acct]]] for acct in accounts
        }
        cur_nodes, cur_adj, cur_degrees = next_nodes, next_adj, next_degrees
    else:
        # Max levels hit; derive partition from current super-nodes.
        super_idx = {sn: idx for idx, sn in enumerate(sorted(set(node_to_super.values())))}
        final_raw = {acct: super_idx[node_to_super[acct]] for acct in accounts}
        warnings.append(f"Louvain reached max_levels={max_levels} before full convergence.")

    # Compute modularity on the original (level-0) graph.
    modularity = _compute_modularity(base_adj, base_degrees, final_raw, two_m)

    # Canonical community relabeling ordered by sorted member tuples.
    grouped: dict[int, list[str]] = defaultdict(list)
    for acct, cid in final_raw.items():
        grouped[cid].append(acct)
    canonical_groups = sorted(tuple(sorted(members)) for members in grouped.values())
    communities = {
        f"comm-{idx:03d}": members for idx, members in enumerate(canonical_groups, 1)
    }
    memberships = {
        acct: cid
        for cid, members in communities.items()
        for acct in members
    }
    memberships = dict(sorted(memberships.items()))

    return CommunityResult(
        memberships=memberships,
        communities=communities,
        modularity=modularity,
        seed=seed,
        total_weight=total_weight,
        num_levels=num_levels,
        warnings=tuple(warnings),
    )
