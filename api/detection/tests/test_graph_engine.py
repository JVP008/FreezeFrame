"""Comprehensive unit and AT-02 acceptance tests for api.detection (pure Python stdlib)."""

import random
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from pathlib import Path

import pytest

from api.app.detector_adapter import Detection, Detector
from api.app.ingestion import parse_custom_csv
from api.detection import (
    DEFAULT_LOUVAIN_SEED,
    DETECTOR_VERSION,
    MULTI_HOP_MAX_HOPS,
    MULTI_HOP_MAX_TRANSFERS,
    RISK_PROXIMITY_DECAY,
    analyze_graph,
    build_multigraph,
    compute_risk_proximity,
    detect_communities,
    detect_fan_in,
    detect_fan_out,
    detect_ordered_cycles,
    detect_relays,
    detect_splits,
    get_graph_detector,
    graph_detector,
    make_graph_detector,
    trace_multi_hop,
)
from api.shared.models import NormalizedTransfer

ROOT = Path(__file__).resolve().parents[3]
TRANSFERS_CSV = ROOT / "contracts" / "transfers.csv"
MERCHANT_CSV = ROOT / "contracts" / "merchant.csv"


def _utc(minute: int, *, hour: int = 9, second: int = 0) -> datetime:
    return datetime(2026, 1, 1, hour, minute, second, tzinfo=UTC)


def _tx(
    tid: str,
    sender: str,
    receiver: str,
    occurred: datetime,
    amount: int,
    *,
    observed: datetime | None = None,
    paid_currency: str = "INR",
    paid_scale: int | None = 2,
    received_amount: int | None = None,
    received_currency: str | None = None,
    received_scale: int | None = None,
) -> NormalizedTransfer:
    obs = occurred if observed is None else observed
    rec_amt = amount if received_amount is None else received_amount
    rec_cur = paid_currency if received_currency is None else received_currency
    rec_scale = paid_scale if received_scale is None else received_scale
    return NormalizedTransfer(
        transfer_id=tid,
        sender_id=sender,
        receiver_id=receiver,
        occurred_at=occurred,
        observed_at=obs,
        observed_at_assumed=(observed is None),
        paid_minor=amount,
        paid_currency=paid_currency,
        paid_currency_scale=paid_scale,
        received_minor=rec_amt,
        received_currency=rec_cur,
        received_currency_scale=rec_scale,
        source_row_id=f"test:{tid}",
    )


def _load_contract_transfers(path: Path) -> list[NormalizedTransfer]:
    res = parse_custom_csv(path.read_bytes(), filename=path.name)
    assert res.ok, res.errors
    return list(res.transfers)


# ---------------------------------------------------------------------------
# 1. Multigraph builder: parallel edges, strict as_of visibility, ordering
# ---------------------------------------------------------------------------


def test_multigraph_preserves_parallel_edges_and_deterministic_order():
    rows = [
        _tx("E3", "A", "B", _utc(5), 10000),
        _tx("E1", "A", "B", _utc(2), 20000),
        _tx("E2", "A", "B", _utc(2), 30000),
        _tx("E4", "B", "A", _utc(6), 15000),
    ]
    g = build_multigraph(rows, as_of=_utc(10))
    assert g.edge_count == 4
    assert g.accounts == ("A", "B")
    parallel = g.parallel_edges("A", "B")
    assert [e.transfer_id for e in parallel] == ["E1", "E2", "E3"]
    assert [e.paid_minor for e in parallel] == [20000, 30000, 10000]
    assert [e.transfer_id for e in g.outgoing("A")] == ["E1", "E2", "E3"]
    assert [e.transfer_id for e in g.incoming("B")] == ["E1", "E2", "E3"]
    # Undirected projection sums payment counts across both directions while keeping edges intact.
    assert g.undirected_projection_weights() == {("A", "B"): 4}


def test_multigraph_strictly_filters_occurred_and_observed_at_as_of():
    rows = [
        _tx("T_VIS", "A", "B", _utc(1), 1000, observed=_utc(2)),
        _tx("T_DELAYED", "B", "C", _utc(3), 1000, observed=_utc(11)),
        _tx("T_FUTURE", "C", "D", _utc(12), 1000, observed=_utc(12)),
    ]
    g_10 = build_multigraph(rows, as_of=_utc(10))
    assert [e.transfer_id for e in g_10.edges] == ["T_VIS"]
    assert g_10.excluded_future_count == 2

    g_11 = build_multigraph(rows, as_of=_utc(11))
    assert [e.transfer_id for e in g_11.edges] == ["T_VIS", "T_DELAYED"]
    assert g_11.excluded_future_count == 1

    # Naive datetime rejected.
    with pytest.raises(ValueError, match="timezone"):
        build_multigraph(rows, as_of=datetime(2026, 1, 1, 9, 10))


def test_multigraph_rejects_conflicting_duplicate_ids():
    rows = [
        _tx("DUP", "A", "B", _utc(1), 1000),
        _tx("DUP", "A", "C", _utc(1), 1000),
    ]
    with pytest.raises(ValueError, match="Conflicting duplicate"):
        build_multigraph(rows, as_of=_utc(5))


def test_multigraph_collapses_exact_duplicate_transfer_id():
    r = _tx("DUP", "A", "B", _utc(1), 1000)
    g = build_multigraph([r, r], as_of=_utc(5))
    assert g.edge_count == 1


# ---------------------------------------------------------------------------
# 2. AT-02 timeline check on contracts/transfers.csv
# ---------------------------------------------------------------------------


def test_at02_transfers_timeline_and_rewind():
    rows = _load_contract_transfers(TRANSFERS_CSV)
    detector: Detector = get_graph_detector()

    # At 09:04: NO relay alert yet (complaint exists separately, not in payments).
    d_04 = detector(rows, as_of=_utc(4), method="rules")
    assert isinstance(d_04, Detection)
    assert d_04.version == DETECTOR_VERSION
    assert d_04.findings == []

    # At 09:08: relay visible (A forwarded 90%, B forwarded 66.7%), NO loop yet.
    d_08 = detector(rows, as_of=_utc(8), method="rules")
    assert len(d_08.findings) == 1
    f_08 = d_08.findings[0]
    assert f_08.first_alert_at == _utc(8)
    assert f_08.anchor_accounts == ["A", "B"]
    assert f_08.evidence_ids == ["T01", "T02", "T03", "T04", "T05", "T06"]
    assert f_08.later_evidence_ids == []
    assert f_08.later_evidence_visible_from == {}
    assert any("90%" in r and "T05" in r for r in f_08.reasons)
    assert any("66.7%" in r and "T06" in r for r in f_08.reasons)
    assert not any("loop" in r.lower() for r in f_08.reasons)

    # At 09:10: SAME case_id and first_alert_at; T07 loop added in later_evidence.
    d_10 = detector(rows, as_of=_utc(10), method="rules")
    assert len(d_10.findings) == 1
    f_10 = d_10.findings[0]
    assert f_10.case_id == f_08.case_id
    assert f_10.first_alert_at == _utc(8)
    assert f_10.evidence_ids == f_08.evidence_ids
    assert f_10.reasons == f_08.reasons
    assert f_10.later_evidence_ids == ["T07"]
    assert f_10.later_evidence_visible_from == {"T07": _utc(10)}
    assert any("loop" in r.lower() and "T07" in r for r in f_10.later_reasons)
    assert f_10.score > f_08.score

    # Verify standalone cycle detector matches at 09:08 vs 09:10.
    a_08 = analyze_graph(rows, as_of=_utc(8))
    assert a_08.cycles.findings == ()
    a_10 = analyze_graph(rows, as_of=_utc(10))
    assert len(a_10.cycles.findings) == 1
    cyc = a_10.cycles.findings[0]
    assert cyc.transfer_ids == ("T05", "T06", "T07")
    assert cyc.accounts == ("A", "B", "C", "A")
    assert cyc.hop_count == 3
    assert cyc.detected_at == _utc(10)

    # Verify risk proximity from A at 09:10: A=1, B=0.5, C=0.25 (exact 0.5 ** hops).
    prox = compute_risk_proximity(a_10.multigraph, ["A"])
    assert prox.is_fraud_probability is False
    assert prox.metric_kind == "graph_proximity"
    assert prox.scores["A"].proximity_exact == Fraction(1, 1)
    assert prox.scores["B"].proximity_exact == Fraction(1, 2)
    assert prox.scores["C"].proximity_exact == Fraction(1, 4)
    assert prox.scores["B"].shortest_path_transfer_ids == ("T05",)
    assert prox.scores["C"].shortest_path_transfer_ids == ("T05", "T06")

    # At 09:12: T08 joins later evidence and forms a 3-stage relay (A -> B -> C -> X).
    d_12 = detector(rows, as_of=_utc(12), method="rules")
    f_12 = d_12.findings[0]
    assert f_12.case_id == f_08.case_id
    assert f_12.later_evidence_ids == ["T07", "T08"]
    assert f_12.later_evidence_visible_from == {"T07": _utc(10), "T08": _utc(12)}
    assert any("Multi-stage relay (3 hops)" in r for r in f_12.later_reasons)

    # Rewind back to 09:08 produces identical output with zero future leakage.
    assert detector(rows, as_of=_utc(8), method="rules") == d_08


def test_at02_delayed_t06_cannot_create_earlier_evidence():
    rows = _load_contract_transfers(TRANSFERS_CSV)
    delayed_rows = [
        r.model_copy(update={"observed_at": _utc(11), "available_at": _utc(11)})
        if r.transfer_id == "T06"
        else r
        for r in rows
    ]
    # At 09:08 and 09:10: T06 is invisible, so NO relay and NO loop!
    for minute in (4, 8, 10):
        res = analyze_graph(delayed_rows, as_of=_utc(minute))
        assert res.relays.findings == ()
        assert res.cycles.findings == ()
        assert graph_detector(delayed_rows, as_of=_utc(minute), method="rules").findings == []

    # At 09:11: both relay and loop become available with first_alert_at=09:11.
    d_11 = graph_detector(delayed_rows, as_of=_utc(11), method="rules")
    assert len(d_11.findings) == 1
    assert d_11.findings[0].first_alert_at == _utc(11)
    assert "T06" in d_11.findings[0].evidence_ids
    assert "T07" in d_11.findings[0].evidence_ids
    a_11 = analyze_graph(delayed_rows, as_of=_utc(11))
    assert len(a_11.cycles.findings) == 1
    assert a_11.cycles.findings[0].detected_at == _utc(11)


# ---------------------------------------------------------------------------
# 3. Merchant negative & context check on contracts/merchant.csv
# ---------------------------------------------------------------------------


def test_merchant_csv_no_relay_alert_and_context_preserved():
    rows = _load_contract_transfers(MERCHANT_CSV)
    analysis = analyze_graph(rows, as_of=_utc(10))

    # Single forwarding stage (MERCHANT-01 -> SETTLEMENT-01) is NOT a rapid relay.
    assert analysis.relays.findings == ()
    assert analysis.cycles.findings == ()
    assert graph_detector(rows, as_of=_utc(10), method="rules").findings == []

    # Fan-in surfaces MERCHANT-01 strictly as contextual merchant pattern, never proof.
    assert len(analysis.fan_in) == 1
    fi = analysis.fan_in[0]
    assert fi.account_id == "MERCHANT-01"
    assert len(fi.distinct_senders) == 6
    assert fi.total_received_minor == 1_200_000
    assert fi.is_proof_of_wrongdoing is False
    assert fi.merchant_context.merchant_like is True
    assert fi.merchant_context.is_proof_of_wrongdoing is False
    assert fi.merchant_context.settlement_ratio_exact == Fraction(9, 10)
    assert "not proof" in fi.merchant_context.explanation.lower() or "merchant" in fi.merchant_context.explanation.lower()


# ---------------------------------------------------------------------------
# 4. Individual detectors: positive & negative cases
# ---------------------------------------------------------------------------


def test_relay_positive_multistage_and_negative_cases():
    # Positive 3-stage relay: P -> A -> B -> C -> D (all 90% within 15m).
    pos = [
        _tx("C1", "P", "A", _utc(0), 100000),
        _tx("H1", "A", "B", _utc(2), 90000),
        _tx("H2", "B", "C", _utc(4), 81000),
        _tx("H3", "C", "D", _utc(6), 72900),
    ]
    g_pos = build_multigraph(pos, as_of=_utc(10))
    res = detect_relays(g_pos)
    stages = {f.stage_count for f in res.findings}
    assert 2 in stages
    assert 3 in stages
    three = [f for f in res.findings if f.stage_count == 3][0]
    assert three.accounts == ("A", "B", "C", "D")
    assert [h.transfer_id for h in three.hop_edges] == ["H1", "H2", "H3"]

    # Negative 1: tied timestamps rejected.
    tied = [
        _tx("C1", "P", "A", _utc(0), 100000),
        _tx("H1", "A", "B", _utc(2), 90000),
        _tx("H2", "B", "C", _utc(2), 81000),
    ]
    assert detect_relays(build_multigraph(tied, as_of=_utc(10))).findings == ()

    # Negative 2: forwarding ratio below 50% (49%) rejected; exactly 50% accepted.
    low_ratio = [
        _tx("C1", "P", "A", _utc(0), 100000),
        _tx("H1", "A", "B", _utc(2), 49000),
        _tx("H2", "B", "C", _utc(4), 40000),
    ]
    assert detect_relays(build_multigraph(low_ratio, as_of=_utc(10))).findings == ()

    exact_50 = [
        _tx("C1", "P", "A", _utc(0), 100000),
        _tx("H1", "A", "B", _utc(2), 50000),
        _tx("H2", "B", "C", _utc(4), 62500),  # exactly 125%
    ]
    exact_res = detect_relays(build_multigraph(exact_50, as_of=_utc(10)))
    assert len(exact_res.findings) == 1
    assert exact_res.findings[0].hop_details[0].forwarding_ratio_exact == Fraction(1, 2)
    assert exact_res.findings[0].hop_details[1].forwarding_ratio_exact == Fraction(5, 4)

    # Negative 3: ratio above 125% rejected.
    high_ratio = [
        _tx("C1", "P", "A", _utc(0), 100000),
        _tx("H1", "A", "B", _utc(2), 126000),
        _tx("H2", "B", "C", _utc(4), 100000),
    ]
    assert detect_relays(build_multigraph(high_ratio, as_of=_utc(10))).findings == ()

    # Negative 4: hop gap > 15 min rejected.
    late_gap = [
        _tx("C1", "P", "A", _utc(0), 100000),
        _tx("H1", "A", "B", _utc(2), 90000),
        _tx("H2", "B", "C", _utc(18), 80000),
    ]
    assert detect_relays(build_multigraph(late_gap, as_of=_utc(20))).findings == ()


def test_ordered_cycles_positive_and_negative():
    # Positive: strictly ordered 3-cycle and 2-cycle.
    pos = [
        _tx("E1", "A", "B", _utc(1), 1000),
        _tx("E2", "B", "C", _utc(3), 1000),
        _tx("E3", "C", "A", _utc(5), 1000),
    ]
    g_pos = build_multigraph(pos, as_of=_utc(10))
    c_pos = detect_ordered_cycles(g_pos)
    assert len(c_pos.findings) == 1
    assert c_pos.findings[0].transfer_ids == ("E1", "E2", "E3")

    # Negative: truly non-monotonic cycle (no rotation is strictly time-ordered).
    # A->B (09:05), B->C (09:04), C->A (09:06) fails from every starting vertex.
    backward = [
        _tx("E1", "A", "B", _utc(5), 1000),
        _tx("E2", "B", "C", _utc(4), 1000),
        _tx("E3", "C", "A", _utc(6), 1000),
    ]
    assert detect_ordered_cycles(build_multigraph(backward, as_of=_utc(10))).findings == ()

    # Positive rotation: C->A (09:04) -> A->B (09:05) -> B->C (09:06) IS strictly ordered.
    rotated = [
        _tx("E1", "A", "B", _utc(5), 1000),
        _tx("E2", "B", "C", _utc(6), 1000),
        _tx("E3", "C", "A", _utc(4), 1000),
    ]
    rot_res = detect_ordered_cycles(build_multigraph(rotated, as_of=_utc(10)))
    assert len(rot_res.findings) == 1
    assert rot_res.findings[0].transfer_ids == ("E3", "E1", "E2")
    assert rot_res.findings[0].accounts == ("C", "A", "B", "C")

    # Negative: tied return time.
    tied = [
        _tx("E1", "A", "B", _utc(5), 1000),
        _tx("E2", "B", "C", _utc(6), 1000),
        _tx("E3", "C", "A", _utc(6), 1000),
    ]
    assert detect_ordered_cycles(build_multigraph(tied, as_of=_utc(10))).findings == ()

    # Positive: standalone pure cycle (ratios < 50% so no relay fires) exposed when opted in.
    pure_cycle = [
        _tx("E1", "A", "B", _utc(1), 1000),
        _tx("E2", "B", "C", _utc(3), 200),
        _tx("E3", "C", "A", _utc(5), 50),
    ]
    cyc_detector = make_graph_detector(include_standalone_cycles=True)
    d = cyc_detector(pure_cycle, as_of=_utc(10), method="rules")
    assert len(d.findings) == 1
    assert d.findings[0].case_id.startswith("cycle-")
    assert d.findings[0].evidence_ids == ["E1", "E2", "E3"]


def test_ordered_cycle_starting_at_non_min_account_id():
    """Regression test: B -> C (09:01) -> A (09:02) -> B (09:03) must NOT be pruned."""
    rows = [
        _tx("C1", "B", "C", _utc(1), 1000),
        _tx("C2", "C", "A", _utc(2), 1000),
        _tx("C3", "A", "B", _utc(3), 1000),
    ]
    g = build_multigraph(rows, as_of=_utc(10))
    res = detect_ordered_cycles(g)
    assert len(res.findings) == 1
    cyc = res.findings[0]
    assert cyc.transfer_ids == ("C1", "C2", "C3")
    assert cyc.accounts == ("B", "C", "A", "B")
    assert cyc.hop_count == 3
    assert cyc.detected_at == _utc(3)

    # Also verify a 4-hop cycle starting at "Z" passing through "A" and "B".
    rows4 = [
        _tx("D1", "Z", "M", _utc(1), 500),
        _tx("D2", "M", "A", _utc(2), 500),
        _tx("D3", "A", "B", _utc(3), 500),
        _tx("D4", "B", "Z", _utc(4), 500),
    ]
    res4 = detect_ordered_cycles(build_multigraph(rows4, as_of=_utc(10)))
    assert len(res4.findings) == 1
    assert res4.findings[0].transfer_ids == ("D1", "D2", "D3", "D4")
    assert res4.findings[0].accounts == ("Z", "M", "A", "B", "Z")


def test_fan_in_and_fan_out_positive_and_negative():
    rows = [
        # Fan-in to HUB (3 distinct senders)
        _tx("I1", "S1", "HUB", _utc(0), 1000),
        _tx("I2", "S2", "HUB", _utc(2), 1000),
        _tx("I3", "S3", "HUB", _utc(4), 1000),
        # Fan-out from SRC (3 distinct receivers)
        _tx("O1", "SRC", "R1", _utc(1), 500),
        _tx("O2", "SRC", "R2", _utc(3), 500),
        _tx("O3", "SRC", "R3", _utc(5), 500),
        # Below threshold (only 2 senders into SMALL)
        _tx("M1", "X1", "SMALL", _utc(0), 500),
        _tx("M2", "X2", "SMALL", _utc(1), 500),
    ]
    g = build_multigraph(rows, as_of=_utc(10))
    fan_in = detect_fan_in(g)
    fan_out = detect_fan_out(g)

    assert [f.account_id for f in fan_in] == ["HUB"]
    assert fan_in[0].is_proof_of_wrongdoing is False
    assert fan_in[0].total_received_minor == 3000

    assert [f.account_id for f in fan_out] == ["SRC"]
    assert fan_out[0].is_proof_of_wrongdoing is False
    assert fan_out[0].total_paid_minor == 1500


def test_split_detection_positive_and_negative():
    pos = [
        _tx("IN1", "SRC", "SPLITTER", _utc(0), 100000),
        _tx("OUT1", "SPLITTER", "R1", _utc(3), 30000),
        _tx("OUT2", "SPLITTER", "R2", _utc(6), 30000),
        _tx("OUT3", "SPLITTER", "R3", _utc(9), 25000),
    ]
    splits = detect_splits(build_multigraph(pos, as_of=_utc(15)))
    assert len(splits) == 1
    s = splits[0]
    assert s.account_id == "SPLITTER"
    assert s.incoming_minor == 100000
    assert s.total_outgoing_minor == 85000
    assert s.split_ratio_exact == Fraction(17, 20)
    assert s.transfer_ids == ("IN1", "OUT1", "OUT2", "OUT3")

    # Negative 1: outgoing occurs at same timestamp (tied) as incoming.
    tied = [
        _tx("IN1", "SRC", "SPLITTER", _utc(0), 100000),
        _tx("OUT1", "SPLITTER", "R1", _utc(0), 40000),
        _tx("OUT2", "SPLITTER", "R2", _utc(0), 40000),
    ]
    assert detect_splits(build_multigraph(tied, as_of=_utc(10))) == ()

    # Negative 2: single large outgoing (not a split).
    single = [
        _tx("IN1", "SRC", "SPLITTER", _utc(0), 100000),
        _tx("OUT1", "SPLITTER", "R1", _utc(3), 90000),
    ]
    assert detect_splits(build_multigraph(single, as_of=_utc(10))) == ()

    # Negative 3: outgoing outside 15-min window.
    outside = [
        _tx("IN1", "SRC", "SPLITTER", _utc(0), 100000),
        _tx("OUT1", "SPLITTER", "R1", _utc(20), 40000),
        _tx("OUT2", "SPLITTER", "R2", _utc(21), 40000),
    ]
    assert detect_splits(build_multigraph(outside, as_of=_utc(30))) == ()

    # Negative 4: outgoing larger than incoming.
    larger = [
        _tx("IN1", "SRC", "SPLITTER", _utc(0), 50000),
        _tx("OUT1", "SPLITTER", "R1", _utc(2), 60000),
        _tx("OUT2", "SPLITTER", "R2", _utc(4), 60000),
    ]
    assert detect_splits(build_multigraph(larger, as_of=_utc(10))) == ()

    # Standalone split exposed when opted in on make_graph_detector.
    split_det = make_graph_detector(include_standalone_splits=True)
    d = split_det(pos, as_of=_utc(15), method="rules")
    assert len(d.findings) == 1
    assert d.findings[0].case_id.startswith("split-")


# ---------------------------------------------------------------------------
# 5. Multi-hop caps (6 hops & 200 transfers) and explicit truncation warnings
# ---------------------------------------------------------------------------


def test_multihop_enforces_6_hop_cap_with_truncation_warning():
    # 8-hop strictly time-ordered chain: N0 -> N1 -> ... -> N8.
    rows = [
        _tx(f"E{i}", f"N{i}", f"N{i + 1}", _utc(i), 1000)
        for i in range(8)
    ]
    g = build_multigraph(rows, as_of=_utc(20))
    trace = trace_multi_hop(g, "N0", max_hops=6, max_transfers=200)

    assert trace.max_hops == MULTI_HOP_MAX_HOPS
    assert trace.max_transfers == MULTI_HOP_MAX_TRANSFERS
    assert trace.truncated is True
    assert trace.truncation_reason is not None
    assert "max_hops_reached:6" in trace.truncation_reason
    assert len(trace.warnings) >= 1
    assert trace.shortest_hops["N6"] == 6
    assert "N7" not in trace.shortest_hops
    assert "N8" not in trace.shortest_hops

    # Calling with max_hops > 6 clamps strictly to 6 and emits a warning.
    clamped = trace_multi_hop(g, "N0", max_hops=10)
    assert clamped.max_hops == 6
    assert "N7" not in clamped.shortest_hops
    assert any("clamped" in w.lower() for w in clamped.warnings)


def test_multihop_enforces_200_transfer_cap_with_truncation_warning():
    # 250 parallel/outgoing transfers from S0.
    rows = [
        _tx(f"E{i:03d}", "S0", f"T{i:03d}", _utc(0, second=i % 60), 100)
        for i in range(250)
    ]
    g = build_multigraph(rows, as_of=_utc(10))
    trace = trace_multi_hop(g, "S0", max_hops=6, max_transfers=200)

    assert trace.truncated is True
    assert trace.inspected_transfers == MULTI_HOP_MAX_TRANSFERS
    assert trace.truncation_reason is not None
    assert "max_transfers_reached:200" in trace.truncation_reason
    assert len(trace.warnings) >= 1


def test_multihop_exact_boundary_not_truncated():
    rows = [
        _tx(f"E{i}", f"N{i}", f"N{i + 1}", _utc(i), 1000)
        for i in range(6)
    ]
    g = build_multigraph(rows, as_of=_utc(20))
    trace = trace_multi_hop(g, "N0", max_hops=6, max_transfers=200)
    assert trace.truncated is False
    assert trace.truncation_reason is None
    assert trace.shortest_hops["N6"] == 6


# ---------------------------------------------------------------------------
# 6. Seeded Louvain community detection
# ---------------------------------------------------------------------------


def test_louvain_recovers_two_dense_clusters_and_is_deterministic():
    rows: list[NormalizedTransfer] = []
    idx = 0
    # Two dense cliques of 4 nodes each, connected by a single weak bridge.
    for cluster in (("A1", "A2", "A3", "A4"), ("B1", "B2", "B3", "B4")):
        for i, u in enumerate(cluster):
            for v in cluster[i + 1 :]:
                for rep in range(3):
                    idx += 1
                    rows.append(_tx(f"T{idx:03d}", u, v, _utc(rep, second=idx % 60), 1000))
    # Single bridge transfer
    rows.append(_tx("BRIDGE", "A4", "B1", _utc(10), 1000))

    g = build_multigraph(rows, as_of=_utc(20))
    r1 = detect_communities(g, seed=DEFAULT_LOUVAIN_SEED)
    r2 = detect_communities(g, seed=DEFAULT_LOUVAIN_SEED)

    assert r1 == r2
    assert len(r1.communities) == 2
    assert r1.modularity > 0.3
    assert len({r1.memberships[n] for n in ("A1", "A2", "A3", "A4")}) == 1
    assert len({r1.memberships[n] for n in ("B1", "B2", "B3", "B4")}) == 1
    assert r1.memberships["A1"] != r1.memberships["B1"]
    assert r1.total_weight == g.edge_count
    # Directed evidence stays completely intact.
    assert g.edge_by_id("BRIDGE") is not None


def test_louvain_empty_and_isolated_cases():
    empty_g = build_multigraph([], as_of=_utc(10))
    empty_res = detect_communities(empty_g)
    assert empty_res.memberships == {}
    assert empty_res.communities == {}
    assert empty_res.modularity == 0.0

    self_g = build_multigraph([_tx("S1", "A", "A", _utc(1), 500)], as_of=_utc(10))
    self_res = detect_communities(self_g)
    assert self_res.memberships == {"A": "comm-001"}
    assert self_res.total_weight == 0


# ---------------------------------------------------------------------------
# 7. Risk proximity: exact formula, never sums alternative paths
# ---------------------------------------------------------------------------


def test_risk_proximity_exact_shortest_hop_never_sums_paths():
    # Two parallel alternative paths from A to C (both 2 hops) and a direct 1-hop path A -> B.
    rows = [
        _tx("P1A", "A", "M1", _utc(1), 1000),
        _tx("P1B", "M1", "C", _utc(2), 1000),
        _tx("P2A", "A", "M2", _utc(1), 1000),
        _tx("P2B", "M2", "C", _utc(2), 1000),
        _tx("D1", "C", "D", _utc(5), 1000),
        # Backward edge from C -> Z must NOT propagate!
        _tx("BACK", "C", "Z", _utc(1), 1000),
    ]
    g = build_multigraph(rows, as_of=_utc(10))
    res = compute_risk_proximity(g, ["A"])

    assert res.is_fraud_probability is False
    assert res.metric_kind == "graph_proximity"
    assert "not a fraud probability" in res.disclaimer.lower()
    assert res.scores["A"].proximity_exact == Fraction(1, 1)
    assert res.scores["M1"].proximity_exact == RISK_PROXIMITY_DECAY
    assert res.scores["M2"].proximity_exact == Fraction(1, 2)
    # Must be 0.25 (0.5 ** 2), NOT 0.5 (0.25 + 0.25)!
    assert res.scores["C"].proximity_exact == Fraction(1, 4)
    assert res.scores["C"].proximity == 0.25
    assert res.scores["D"].proximity_exact == Fraction(1, 8)
    assert "Z" not in res.scores


def test_risk_proximity_multiple_anchors_takes_min_hops_not_sum():
    rows = [
        _tx("E1", "A1", "B", _utc(1), 1000),
        _tx("E2", "B", "C", _utc(2), 1000),
        _tx("E3", "A2", "C", _utc(1), 1000),
    ]
    g = build_multigraph(rows, as_of=_utc(10))
    res = compute_risk_proximity(g, ["A1", "A2"])
    # C is 2 hops from A1 (0.25) and 1 hop from A2 (0.5) -> must be 0.5, NOT 0.75!
    assert res.scores["C"].shortest_hop_count == 1
    assert res.scores["C"].source_anchor == "A2"
    assert res.scores["C"].proximity_exact == Fraction(1, 2)


# ---------------------------------------------------------------------------
# 8. Multi-currency safety & shuffled input determinism
# ---------------------------------------------------------------------------


def test_multicurrency_never_silently_summed_or_mixed():
    rows = [
        # INR credit insufficient alone (400 USD != 400 INR; INR credit is only 100 INR).
        _tx("INR_IN", "P1", "A", _utc(0), 10000, paid_currency="INR", paid_scale=2),
        _tx("USD_IN", "P2", "A", _utc(0), 90000, paid_currency="USD", paid_scale=2),
        _tx("INR_OUT1", "A", "B", _utc(2), 90000, paid_currency="INR", paid_scale=2),
        _tx("INR_OUT2", "B", "C", _utc(4), 60000, paid_currency="INR", paid_scale=2),
        # Cross-currency FX transfer (paid USD, received EUR) must be skipped safely.
        _tx(
            "FX1",
            "X",
            "Y",
            _utc(1),
            50000,
            paid_currency="USD",
            paid_scale=2,
            received_amount=46000,
            received_currency="EUR",
            received_scale=2,
        ),
        # Unknown scale transfer must never be summed into known-scale buckets.
        _tx("NOSCALE", "P3", "A", _utc(0), 100000, paid_currency="INR", paid_scale=None),
    ]
    analysis = analyze_graph(rows, as_of=_utc(10))
    # Must NOT sum USD + INR + unknown-scale to fabricate a qualifying relay!
    assert analysis.relays.findings == ()
    assert analysis.multigraph.totals_by_currency(analysis.multigraph.edges, side="paid") == {
        ("INR", 2): 160000,
        ("USD", 2): 140000,
    }
    assert any("Multiple currencies" in w for w in analysis.warnings)
    assert any("unknown currency scale" in w.lower() for w in analysis.warnings)
    assert any("incompatible currency" in w.lower() for w in analysis.warnings)


def test_determinism_across_repeated_runs_and_shuffled_inputs():
    rows = _load_contract_transfers(TRANSFERS_CSV)
    # Add a second independent relay with distinct accounts.
    extra = [
        _tx("U01", "Q1", "D", _utc(1), 500000),
        _tx("U02", "Q2", "D", _utc(1), 500000),
        _tx("U05", "D", "E", _utc(4), 900000),
        _tx("U06", "E", "F", _utc(9), 600000),
    ]
    combined = rows + extra
    baseline_analysis = analyze_graph(combined, as_of=_utc(12))
    baseline_det = graph_detector(combined, as_of=_utc(12), method="rules")

    rng = random.Random(20261230)
    for _ in range(10):
        shuffled = list(combined)
        rng.shuffle(shuffled)
        a = analyze_graph(shuffled, as_of=_utc(12))
        d = graph_detector(shuffled, as_of=_utc(12), method="rules")
        assert a.communities == baseline_analysis.communities
        assert a.relays == baseline_analysis.relays
        assert a.cycles == baseline_analysis.cycles
        assert a.fan_in == baseline_analysis.fan_in
        assert a.fan_out == baseline_analysis.fan_out
        assert a.splits == baseline_analysis.splits
        assert a.risk_proximity.scores == baseline_analysis.risk_proximity.scores
        assert d == baseline_det


def test_model_fallback_and_sender_count_scoring():
    rows = _load_contract_transfers(TRANSFERS_CSV)
    model_det = graph_detector(rows, as_of=_utc(8), method="model")
    assert model_det.method == "rules"
    assert any("unavailable" in w.lower() for w in model_det.warnings)

    sender_det = graph_detector(rows, as_of=_utc(8), method="sender_count")
    assert sender_det.method == "sender_count"
    assert sender_det.findings[0].score == 4


def test_multihop_parallel_edges_counted_separately():
    rows = [
        _tx("P1", "A", "B", _utc(1), 1000),
        _tx("P2", "A", "B", _utc(2), 1000),
        _tx("P3", "A", "B", _utc(3), 1000),
    ]
    g = build_multigraph(rows, as_of=_utc(10))
    trace = trace_multi_hop(g, "A")
    assert trace.inspected_transfers == 3
    assert len(trace.paths) == 3
    assert {p.transfer_ids[0] for p in trace.paths} == {"P1", "P2", "P3"}
    assert trace.truncated is False


def test_drop_in_fastapi_detector_override_smoke(tmp_path, monkeypatch):
    """Verify graph_detector satisfies FastAPI /cases, /reviews, and /report invariants."""
    from fastapi.testclient import TestClient

    from api.app.detector_adapter import get_detector
    from api.app.main import app

    monkeypatch.setenv("FREEZEFRAME_DB", str(tmp_path / "graph_smoke.duckdb"))
    app.dependency_overrides[get_detector] = get_graph_detector
    try:
        with TestClient(app) as client:
            res = client.post(
                "/api/v1/runs",
                files={"file": ("transfers.csv", TRANSFERS_CSV.read_bytes(), "text/csv")},
            )
            assert res.status_code == 202
            queue = f"/api/v1/runs/{res.json()['run_id']}/cases"

            assert client.get(queue, params={"as_of": "2026-01-01T09:04:00Z"}).json()["cases"] == []

            q8 = client.get(queue, params={"as_of": "2026-01-01T09:08:00Z"}).json()
            assert q8["model_version"] == DETECTOR_VERSION
            assert q8["total"] == 1
            cid = q8["cases"][0]["case_id"]

            d8 = client.get(f"{queue}/{cid}", params={"as_of": "2026-01-01T09:08:00Z"}).json()
            d10 = client.get(f"{queue}/{cid}", params={"as_of": "2026-01-01T09:10:00Z"}).json()
            assert d10["first_alert_at"] == d8["first_alert_at"]
            assert d10["evidence_ids"] == d8["evidence_ids"]
            assert d10["first_reasons"] == d8["first_reasons"]
            assert d10["later_evidence_ids"] == ["T07"]
            assert d10["later_evidence_visible_from"] == {"T07": "2026-01-01T09:10:00Z"}

            # Review + matching report round-trip at 09:08; 409 on 09:10 mismatch.
            rev = client.post(
                f"{queue}/{cid}/reviews",
                json={
                    "as_of": "2026-01-01T09:08:00Z",
                    "method": "rules",
                    "decision": "Needs context",
                    "reason": "Verify merchant records.",
                },
            )
            assert rev.status_code == 201
            rid = rev.json()["review_id"]
            assert (
                client.get(
                    f"{queue}/{cid}/report",
                    params={"as_of": "2026-01-01T09:08:00Z", "review_id": rid},
                ).status_code
                == 200
            )
            assert (
                client.get(
                    f"{queue}/{cid}/report",
                    params={"as_of": "2026-01-01T09:10:00Z", "review_id": rid},
                ).status_code
                == 409
            )
    finally:
        app.dependency_overrides.pop(get_detector, None)
