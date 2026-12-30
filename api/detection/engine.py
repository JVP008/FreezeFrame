"""Graph intelligence orchestrator and Detector-protocol provider.

Exposes:
- `analyze_graph(...) -> GraphAnalysisResult`: full structured output covering
  multigraph, relays (two-stage + multi-stage), ordered cycles, fan-in/fan-out
  with merchant context, splits, seeded Louvain communities, multi-hop traces,
  and exact SRS GR-06 risk proximity.
- `graph_detector(rows, *, as_of, method) -> Detection`: drop-in provider
  compatible with `api.app.detector_adapter.Detector` and all
  `api/app/routes/investigations.py` snapshot/review/export invariants.
- `make_graph_detector(...)` and `get_graph_detector()`.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
import os
from pathlib import Path

from api.app.detector_adapter import Detection, Detector, Finding
from api.shared.models import NormalizedTransfer as Payment

from .community import CommunityResult, detect_communities
from .constants import (
    DEFAULT_LOUVAIN_SEED,
    DETECTOR_VERSION,
    GROUP_WINDOW,
    MERCHANT_MIN_SENDERS,
    MULTI_HOP_MAX_HOPS,
    MULTI_HOP_MAX_TRANSFERS,
    RELAY_WINDOW,
    RISK_PROXIMITY_DISCLAIMER,
)
from .detectors import (
    CycleDetectionResult,
    FanInFinding,
    FanOutFinding,
    RelayDetectionResult,
    SplitFinding,
    assess_merchant_context,
    detect_fan_in,
    detect_fan_out,
    detect_ordered_cycles,
    detect_relays,
    detect_splits,
)
from .graph import TransactionMultigraph, TransferEdge, build_multigraph, ensure_utc
from .multihop import MultiHopTrace, trace_multi_hop
from .risk_proximity import RiskProximityResult, compute_risk_proximity


@dataclass(frozen=True)
class GraphAnalysisResult:
    """Complete deterministic graph analysis snapshot at a single UTC cutoff."""

    as_of: datetime
    version: str
    multigraph: TransactionMultigraph
    relays: RelayDetectionResult
    cycles: CycleDetectionResult
    fan_in: tuple[FanInFinding, ...]
    fan_out: tuple[FanOutFinding, ...]
    splits: tuple[SplitFinding, ...]
    communities: CommunityResult
    risk_proximity: RiskProximityResult
    traces: dict[str, MultiHopTrace]
    truncated: bool
    truncation_reasons: tuple[str, ...]
    warnings: tuple[str, ...]


def analyze_graph(
    rows: Sequence[Payment],
    *,
    as_of: datetime,
    seed: int = DEFAULT_LOUVAIN_SEED,
    window: timedelta = RELAY_WINDOW,
    max_hops: int = MULTI_HOP_MAX_HOPS,
    max_transfers: int = MULTI_HOP_MAX_TRANSFERS,
    proximity_anchors: Sequence[str] | None = None,
) -> GraphAnalysisResult:
    """Run all deterministic graph detectors and analytics at a single UTC cutoff."""
    cutoff = ensure_utc(as_of, field_name="as_of")
    graph = build_multigraph(rows, as_of=cutoff)
    relays = detect_relays(graph, window=window, max_hops=max_hops)
    cycles = detect_ordered_cycles(
        graph, max_hops=max_hops, max_transfers_per_start=max_transfers
    )
    fan_in = detect_fan_in(graph, window=window)
    fan_out = detect_fan_out(graph, window=window)
    splits = detect_splits(graph, window=window)
    communities = detect_communities(graph, seed=seed)

    if proximity_anchors is None:
        inferred_anchors: set[str] = set()
        for relay in relays.findings:
            inferred_anchors.update(relay.accounts[:-1])
        anchors = sorted(inferred_anchors)
    else:
        anchors = sorted(set(proximity_anchors))

    proximity = compute_risk_proximity(
        graph,
        anchors,
        max_hops=max_hops,
        max_transfers=max_transfers,
        require_strictly_increasing_time=True,
    )

    trunc_reasons: list[str] = []
    if relays.truncated and relays.truncation_reason:
        trunc_reasons.append(f"relays: {relays.truncation_reason}")
    if cycles.truncated and cycles.truncation_reason:
        trunc_reasons.append(f"cycles: {cycles.truncation_reason}")
    if proximity.truncated and proximity.truncation_reason:
        trunc_reasons.append(f"proximity: {proximity.truncation_reason}")

    all_warnings: list[str] = []
    all_warnings.extend(graph.warnings)
    all_warnings.extend(relays.warnings)
    all_warnings.extend(cycles.warnings)
    all_warnings.extend(communities.warnings)
    all_warnings.extend(proximity.warnings)
    if anchors:
        all_warnings.append(RISK_PROXIMITY_DISCLAIMER)

    return GraphAnalysisResult(
        as_of=cutoff,
        version=DETECTOR_VERSION,
        multigraph=graph,
        relays=relays,
        cycles=cycles,
        fan_in=fan_in,
        fan_out=fan_out,
        splits=splits,
        communities=communities,
        risk_proximity=proximity,
        traces=proximity.traces,
        truncated=bool(trunc_reasons),
        truncation_reasons=tuple(trunc_reasons),
        warnings=tuple(dict.fromkeys(all_warnings)),
    )


def _relay_case_id(first_id: str, second_id: str) -> str:
    key = f"{len(first_id)}:{first_id}{second_id}"
    return "relay-" + sha256(key.encode("utf-8")).hexdigest()[:24]


def _cycle_case_id(transfer_ids: tuple[str, ...]) -> str:
    min_idx = min(range(len(transfer_ids)), key=lambda i: transfer_ids[i])
    canon = transfer_ids[min_idx:] + transfer_ids[:min_idx]
    key = "|".join(f"{len(tid)}:{tid}" for tid in canon)
    return "cycle-" + sha256(key.encode("utf-8")).hexdigest()[:24]


def _split_case_id(incoming_id: str, account_id: str) -> str:
    key = f"{len(account_id)}:{account_id}|{len(incoming_id)}:{incoming_id}"
    return "split-" + sha256(key.encode("utf-8")).hexdigest()[:24]


def _make_findings_from_analysis(
    analysis: GraphAnalysisResult,
    *,
    method: str,
    window: timedelta,
    group_window: timedelta,
    include_standalone_cycles: bool,
    include_standalone_splits: bool,
) -> tuple[list[Finding], list[str]]:
    graph = analysis.multigraph
    warnings = list(analysis.warnings)
    warnings.insert(
        0,
        "Graph rules only. A merchant settlement, refund, or payroll batch can resemble a "
        "relay or split. Check source payments.",
    )

    # Group qualifying two-stage relays into stable cases (preserving initial vs later evidence).
    # Multi-stage relay extensions attach to the same case via shared core edges.
    two_stage = [r for r in analysis.relays.findings if r.stage_count == 2]
    multi_stage = [r for r in analysis.relays.findings if r.stage_count > 2]

    groups: list[dict] = []
    for relay in sorted(
        two_stage,
        key=lambda r: (r.first_alert_at, r.hop_edges[0].transfer_id, r.hop_edges[1].transfer_id),
    ):
        first, second = relay.hop_edges
        a, b, c = first.sender_id, second.sender_id, second.receiver_id
        core = {first.transfer_id, second.transfer_id}
        clock = relay.first_alert_at

        group = next(
            (g for g in groups if clock - g["first_alert_at"] <= group_window and g["core"] & core),
            None,
        )
        if group is None:
            group = {
                "case_id": _relay_case_id(first.transfer_id, second.transfer_id),
                "first_alert_at": clock,
                "anchor_accounts": [a, b],
                "core": set(core),
                "initial_ids": [],
                "initial_seen": set(),
                "later_edges": {},
                "later_visible_from": {},
                "initial_reasons": [],
                "later_reasons": [],
                "reason_seen": set(),
                "anchor_senders": set(),
                "has_loop": False,
                "max_stage": 2,
                "has_split": False,
            }
            groups.append(group)
        else:
            group["core"].update(core)

        alert_at: datetime = group["first_alert_at"]

        def _add_edge(edge: TransferEdge, *, is_initial: bool, relevant_at: datetime) -> None:
            tid = edge.transfer_id
            if tid in group["initial_seen"] or tid in group["later_edges"]:
                return
            if is_initial:
                group["initial_seen"].add(tid)
                group["initial_ids"].append(tid)
            else:
                group["later_edges"][tid] = edge
                group["later_visible_from"][tid] = relevant_at

        def _add_reason(text: str, *, is_initial: bool) -> None:
            if text in group["reason_seen"]:
                return
            group["reason_seen"].add(text)
            if is_initial:
                group["initial_reasons"].append(text)
            else:
                group["later_reasons"].append(text)

        relay_is_initial = clock <= alert_at
        ordered_edges = sorted(
            list(relay.credit_edges) + [second],
            key=lambda e: (e.occurred_at, e.available_at, e.transfer_id),
        )
        for edge in ordered_edges:
            _add_edge(
                edge,
                is_initial=relay_is_initial and edge.available_at <= alert_at,
                relevant_at=max(clock, edge.available_at),
            )
            if edge.receiver_id == group["anchor_accounts"][0]:
                group["anchor_senders"].add(edge.sender_id)

        for detail in relay.hop_details:
            _add_reason(
                f"{detail.sender_id} forwarded {detail.forwarding_ratio_display} "
                f"of recent credits via {detail.transfer_id} "
                f"({detail.amount_minor} {detail.currency} minor units).",
                is_initial=relay_is_initial,
            )

        # Compute merchant context strictly from credit/outgoing edges available at `clock`
        # so later arrivals (e.g. T07 at 09:10) never mutate historical `first_reasons`.
        for detail in relay.hop_details:
            hop_credits = [
                e
                for e in relay.credit_edges
                if e.receiver_id == detail.sender_id
                and e.received_bucket == relay.currency_bucket
                and e.available_at <= clock
                and e.occurred_at <= detail.occurred_at
            ]
            distinct_senders = {e.sender_id for e in hop_credits}
            if len(distinct_senders) >= MERCHANT_MIN_SENDERS:
                snapshot_edges = [
                    e for e in graph.edges if e.available_at <= clock and e.occurred_at <= clock
                ]
                at_clock_graph = TransactionMultigraph(as_of=clock, edges=snapshot_edges)
                ctx = assess_merchant_context(
                    at_clock_graph,
                    detail.sender_id,
                    relay.currency_bucket,
                    detail.occurred_at,
                    window,
                    sum(e.received_minor for e in hop_credits),
                    len(distinct_senders),
                )
                if ctx.merchant_like:
                    _add_reason(
                        f"Context: {ctx.explanation}",
                        is_initial=relay_is_initial,
                    )

        # Follow-on edges out of C within the 15-min window (ordered loop closure or onward exit).
        for follow in graph.outgoing(c, include_self_loops=False):
            if not (timedelta(0) < follow.occurred_at - second.occurred_at <= window):
                continue
            follow_is_initial = relay_is_initial and follow.available_at <= alert_at
            relevant_at = max(clock, follow.available_at)
            if follow.receiver_id == a:
                reason = (
                    f"Ordered loop closed by {follow.transfer_id} from {c} to {a}."
                )
                group["has_loop"] = True
            else:
                reason = (
                    f"{c} forwarded funds in {follow.transfer_id}. Attribution is unknown."
                )
            _add_edge(follow, is_initial=follow_is_initial, relevant_at=relevant_at)
            _add_reason(reason, is_initial=follow_is_initial)

    # Attach multi-stage relay enrichment only when all its edges are already visible.
    for ext in multi_stage:
        ext_core = {h.transfer_id for h in ext.hop_edges}
        for group in groups:
            if not (group["core"] & ext_core):
                continue
            if ext.first_alert_at - group["first_alert_at"] > group_window:
                continue
            group["max_stage"] = max(group["max_stage"], ext.stage_count)
            is_initial = ext.first_alert_at <= group["first_alert_at"]
            for h in ext.hop_edges:
                if h.transfer_id not in group["initial_seen"] and h.transfer_id not in group["later_edges"]:
                    if is_initial and h.available_at <= group["first_alert_at"]:
                        group["initial_seen"].add(h.transfer_id)
                        group["initial_ids"].append(h.transfer_id)
                    else:
                        group["later_edges"][h.transfer_id] = h
                        group["later_visible_from"][h.transfer_id] = max(
                            ext.first_alert_at, h.available_at
                        )
            msg = (
                f"Multi-stage relay ({ext.stage_count} hops): "
                f"{' -> '.join(ext.accounts)} ({', '.join(h.transfer_id for h in ext.hop_edges)})."
            )
            if msg not in group["reason_seen"]:
                group["reason_seen"].add(msg)
                (group["initial_reasons"] if is_initial else group["later_reasons"]).append(msg)

    relay_core_all: set[str] = set()
    for group in groups:
        relay_core_all.update(group["core"])

    # Attach deeper ordered cycles (if any) matching a relay core.
    standalone_cycles = []
    for cycle in analysis.cycles.findings:
        matched_group = next(
            (
                g
                for g in groups
                if g["core"] & set(cycle.transfer_ids)
                and cycle.detected_at - g["first_alert_at"] <= group_window
            ),
            None,
        )
        if matched_group is not None:
            matched_group["has_loop"] = True
            is_initial = cycle.detected_at <= matched_group["first_alert_at"]
            for edge in cycle.edges:
                tid = edge.transfer_id
                if tid not in matched_group["initial_seen"] and tid not in matched_group["later_edges"]:
                    if is_initial and edge.available_at <= matched_group["first_alert_at"]:
                        matched_group["initial_seen"].add(tid)
                        matched_group["initial_ids"].append(tid)
                    else:
                        matched_group["later_edges"][tid] = edge
                        matched_group["later_visible_from"][tid] = max(
                            cycle.detected_at, edge.available_at
                        )
            # Only append longer cycles if not already covered by the 3-hop close message.
            if cycle.hop_count > 3:
                msg = (
                    f"Ordered loop ({cycle.hop_count} hops): "
                    f"{' -> '.join(cycle.accounts)} ({', '.join(cycle.transfer_ids)})."
                )
                if msg not in matched_group["reason_seen"]:
                    matched_group["reason_seen"].add(msg)
                    (matched_group["initial_reasons"] if is_initial else matched_group["later_reasons"]).append(msg)
        elif include_standalone_cycles:
            standalone_cycles.append(cycle)

    # Emit Finding objects for grouped relays.
    findings: list[Finding] = []
    for group in groups:
        later_ids = [
            edge.transfer_id
            for edge in sorted(
                group["later_edges"].values(),
                key=lambda e: (e.occurred_at, e.available_at, e.transfer_id),
            )
        ]
        visible_from = {tid: group["later_visible_from"][tid] for tid in sorted(later_ids)}
        if method == "sender_count":
            score: int | float = len(group["anchor_senders"])
        else:
            # Preserve exact baseline ordering: 1 for 2-stage relay, +1 for ordered loop,
            # +0.5 per extra relay stage beyond 2.
            score = 1 + int(group["has_loop"]) + 0.5 * (group["max_stage"] - 2)
        findings.append(
            Finding(
                case_id=group["case_id"],
                first_alert_at=group["first_alert_at"],
                anchor_accounts=group["anchor_accounts"],
                evidence_ids=group["initial_ids"],
                reasons=group["initial_reasons"],
                score=score,
                later_evidence_ids=later_ids,
                later_reasons=group["later_reasons"],
                later_evidence_visible_from=visible_from,
            )
        )

    for cycle in standalone_cycles:
        cid = _cycle_case_id(cycle.transfer_ids)
        score = 1 if method == "sender_count" else 1.5
        findings.append(
            Finding(
                case_id=cid,
                first_alert_at=cycle.detected_at,
                anchor_accounts=[cycle.accounts[0]],
                evidence_ids=list(cycle.transfer_ids),
                reasons=[
                    f"Ordered loop ({cycle.hop_count} hops): "
                    f"{' -> '.join(cycle.accounts)} ({', '.join(cycle.transfer_ids)})."
                ],
                score=score,
            )
        )

    if include_standalone_splits:
        for split in analysis.splits:
            if set(split.transfer_ids) & relay_core_all:
                continue
            cid = _split_case_id(split.incoming_edge.transfer_id, split.account_id)
            findings.append(
                Finding(
                    case_id=cid,
                    first_alert_at=split.detected_at,
                    anchor_accounts=[split.account_id],
                    evidence_ids=list(split.transfer_ids),
                    reasons=[split.explanation],
                    score=1 if method == "sender_count" else 1.0,
                )
            )

    return findings, list(dict.fromkeys(warnings))


def _format_feature_contributions(
    model_version: str,
    contributions: dict[str, float] | None,
    *,
    top_k: int = 3,
) -> str:
    """Format top reliable model feature contributions (ranking signal, not probability)."""
    if not contributions:
        return (
            f"Ranking contributions from {model_version} "
            "(not a fraud probability): unavailable."
        )
    top_terms = sorted(
        ((name, float(val)) for name, val in contributions.items() if abs(val) > 0.0),
        key=lambda item: (-abs(item[1]), item[0]),
    )[:top_k]
    if not top_terms:
        return (
            f"Ranking contributions from {model_version} "
            "(not a fraud probability): all feature contributions were +0.000."
        )
    summary = ", ".join(f"{name}={val:+.3f}" for name, val in top_terms)
    return (
        f"Ranking contributions from {model_version} "
        f"(not a fraud probability): {summary}."
    )


def make_graph_detector(
    *,
    seed: int = DEFAULT_LOUVAIN_SEED,
    window: timedelta = RELAY_WINDOW,
    group_window: timedelta = GROUP_WINDOW,
    max_hops: int = MULTI_HOP_MAX_HOPS,
    max_transfers: int = MULTI_HOP_MAX_TRANSFERS,
    include_standalone_cycles: bool = False,
    include_standalone_splits: bool = False,
) -> Detector:
    """Create a configured pure-Python Detector compatible with api.app.detector_adapter."""

    def _detect(rows: Sequence[Payment], *, as_of: datetime, method: str) -> Detection:
        analysis = analyze_graph(
            rows,
            as_of=as_of,
            seed=seed,
            window=window,
            max_hops=max_hops,
            max_transfers=max_transfers,
        )
        effective_method = "rules" if method == "model" else method
        findings, warnings = _make_findings_from_analysis(
            analysis,
            method=effective_method,
            window=window,
            group_window=group_window,
            include_standalone_cycles=include_standalone_cycles,
            include_standalone_splits=include_standalone_splits,
        )
        if method != "model":
            return Detection(effective_method, DETECTOR_VERSION, findings, warnings)

        # Lazily import api.model so pure graph detection has zero ML import overhead.
        from api.model.inference import DEFAULT_MODEL_DIR, rank_candidates

        # Server-configured model directory ONLY (never accept user-uploaded model files).
        env_model_dir = os.getenv("FREEZEFRAME_MODEL_DIR", "").strip()
        model_dir = Path(env_model_dir) if env_model_dir else DEFAULT_MODEL_DIR
        ranking = rank_candidates(
            findings,
            rows,
            as_of=as_of,
            method="model",
            model_dir=model_dir,
        )
        all_warnings = list(dict.fromkeys([*warnings, *ranking.warnings]))
        if ranking.actual_method != "model" or ranking.fallback_used:
            return Detection("rules", DETECTOR_VERSION, findings, all_warnings)

        ranked_by_id = {entry.case_id: entry for entry in ranking.ranked}
        updated_findings: list[Finding] = []
        for finding in findings:
            entry = ranked_by_id.get(finding.case_id)
            if entry is None:
                return Detection(
                    "rules",
                    DETECTOR_VERSION,
                    findings,
                    list(
                        dict.fromkeys(
                            [
                                *all_warnings,
                                "Trained model unavailable; ranking omitted a candidate. "
                                "Explicitly fell back to graph rules.",
                            ]
                        )
                    ),
                )
            contrib_note = _format_feature_contributions(
                ranking.model_version, entry.feature_contributions
            )
            updated_findings.append(
                Finding(
                    case_id=finding.case_id,
                    first_alert_at=finding.first_alert_at,
                    anchor_accounts=list(finding.anchor_accounts),
                    evidence_ids=list(finding.evidence_ids),
                    reasons=[*finding.reasons, contrib_note],
                    score=float(entry.score),
                    later_evidence_ids=list(finding.later_evidence_ids),
                    later_reasons=list(finding.later_reasons),
                    later_evidence_visible_from=dict(finding.later_evidence_visible_from),
                )
            )
        return Detection("model", ranking.model_version, updated_findings, all_warnings)

    return _detect


graph_detector: Detector = make_graph_detector()


def get_graph_detector() -> Detector:
    """Return the default graph-intelligence Detector provider."""
    return graph_detector
