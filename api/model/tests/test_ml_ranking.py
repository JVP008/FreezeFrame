"""Comprehensive pure-Python test suite for api.model ranking pipeline.

NOTE:
  - Uses SYNTHETIC development fixtures clearly marked ``is_synthetic_dev=True``
    for end-to-end trainer/loader/inference contract testing.
  - Zero fabricated accuracy/precision/recall/confidence/benchmark metrics.
  - Honest verification of ``lightgbm`` availability status in this environment.
"""

from __future__ import annotations

import csv
import json
import math
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from api.model import (
    FEATURE_NAMES,
    FEATURE_SCHEMA_VERSION,
    CandidateInput,
    GraphRuleRanker,
    LightGBMUnavailableError,
    ModelArtifactError,
    ModelMetadata,
    ProhibitedFeatureError,
    RealLightGBMBackend,
    SenderCountRanker,
    SplitLeakageError,
    TemporalLeakageError,
    TrainingRecord,
    compute_sha256_bytes,
    extract_candidate_features,
    feature_vector,
    filter_visible_transfers,
    is_lightgbm_available,
    load_model_bundle,
    rank_candidates,
    save_metadata,
    train_ranker,
    validate_feature_names,
    validate_train_holdout_split,
)
from api.shared.models import NormalizedTransfer

ROOT = Path(__file__).resolve().parents[3]


def _utc(hour: int, minute: int, second: int = 0, *, day: int = 1) -> datetime:
    return datetime(2026, 1, day, hour, minute, second, tzinfo=timezone.utc)


def _tx(
    tid: str,
    sender: str,
    receiver: str,
    occurred_at: datetime,
    amount_minor: int,
    *,
    observed_at: datetime | None = None,
    paid_currency: str = "INR",
    paid_scale: int | None = 2,
    received_minor: int | None = None,
    received_currency: str | None = None,
    received_scale: int | None = None,
) -> NormalizedTransfer:
    obs = observed_at or occurred_at
    return NormalizedTransfer(
        transfer_id=tid,
        sender_id=sender,
        receiver_id=receiver,
        occurred_at=occurred_at,
        observed_at=obs,
        paid_minor=amount_minor,
        paid_currency=paid_currency,
        paid_currency_scale=paid_scale,
        received_minor=amount_minor if received_minor is None else received_minor,
        received_currency=paid_currency if received_currency is None else received_currency,
        received_currency_scale=paid_scale if received_scale is None else received_scale,
        source_row_id=f"row:{tid}",
    )


def _load_contract_csv(name: str) -> list[NormalizedTransfer]:
    path = ROOT / "contracts" / name
    rows: list[NormalizedTransfer] = []
    with path.open("r", encoding="utf-8", newline="") as handle:
        for idx, row in enumerate(csv.DictReader(handle), start=2):
            occ = datetime.fromisoformat(row["occurred_at"].replace("Z", "+00:00"))
            obs_raw = row.get("observed_at") or row["occurred_at"]
            obs = datetime.fromisoformat(obs_raw.replace("Z", "+00:00"))
            amt = int(row["amount_paise"])
            curr = row["currency"]
            rows.append(
                NormalizedTransfer(
                    transfer_id=row["transfer_id"],
                    sender_id=row["sender_id"],
                    receiver_id=row["receiver_id"],
                    occurred_at=occ,
                    observed_at=obs,
                    paid_minor=amt,
                    paid_currency=curr,
                    paid_currency_scale=2,
                    received_minor=amt,
                    received_currency=curr,
                    received_currency_scale=2,
                    source_row_id=f"row:{idx}",
                )
            )
    return rows


class _SyntheticTestBackend:
    """Explicitly labeled test-only stub backend verifying the trainer/inference contract.

    NOT a LightGBM model and NEVER wired into production defaults.
    Saves a deterministic JSON linear weight vector solely to exercise artifact
    persistence, SHA-256 verification, schema checking, and contribution plumbing
    in environments where optional ``lightgbm`` is not installed.
    """

    library_name = "synthetic-test-stub"

    def library_version(self) -> str:
        return "0.0.0-test-only"

    def fit(
        self,
        matrix: Any,
        labels: Any,
        *,
        groups: Any,
        objective: str,
        hyperparams: dict[str, Any],
        seed: int,
    ) -> dict[str, Any]:
        # Deterministic tiny stub payload (zero claimed ML validity).
        n_features = len(matrix[0]) if matrix else 0
        weights = [0.0] * n_features
        for idx in range(n_features):
            if idx == FEATURE_NAMES.index("circular_flow_indicator"):
                weights[idx] = 2.0
            elif idx == FEATURE_NAMES.index("forwarding_ratio"):
                weights[idx] = 1.0
        return {"weights": weights, "bias": 0.1, "objective": objective, "seed": seed}

    def predict(self, model: dict[str, Any], matrix: Any, *, objective: str) -> list[float]:
        weights = model["weights"]
        bias = float(model["bias"])
        out: list[float] = []
        for row in matrix:
            score = bias
            for w, x in zip(weights, row, strict=True):
                if not math.isnan(x):
                    score += w * x
            out.append(score)
        return out

    def predict_contrib(
        self, model: dict[str, Any], matrix: Any, *, n_features: int
    ) -> tuple[list[list[float]], list[float]]:
        weights = model["weights"]
        bias = float(model["bias"])
        contribs: list[list[float]] = []
        biases: list[float] = []
        for row in matrix:
            contribs.append([0.0 if math.isnan(x) else w * x for w, x in zip(weights, row, strict=True)])
            biases.append(bias)
        return contribs, biases

    def save_model(self, model: dict[str, Any], path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(model, sort_keys=True), encoding="utf-8")

    def load_model(self, path: Path, *, objective: str) -> dict[str, Any]:
        return json.loads(path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# 1. Feature extraction correctness & multi-currency / scale safety
# ---------------------------------------------------------------------------


def test_feature_extraction_on_worked_relay_and_loop():
    txs = _load_contract_csv("transfers.csv")
    cand = CandidateInput(
        case_id="case-relay",
        anchor_accounts=("A", "B"),
        evidence_ids=("T01", "T02", "T03", "T04", "T05", "T06", "T07", "T08"),
        first_alert_at=_utc(9, 8),
    )

    f08 = extract_candidate_features(cand, txs, as_of=_utc(9, 8))
    assert f08.values["distinct_incoming_senders"] == 4
    assert f08.values["distinct_outgoing_receivers"] == 1
    assert f08.values["circular_flow_indicator"] == 0
    assert f08.values["circular_flow_count"] == 0
    assert f08.values["multi_currency_or_unscaled"] == 0
    assert f08.values["has_same_currency_inflow"] == 1
    # Per-anchor rolling 15-min windows: A forwards 900k/1M = 0.90, B forwards 600k/900k = 0.667.
    # Max per-anchor ratio preserves the strongest relay signal without double-counting T05.
    assert f08.values["forwarding_ratio"] == pytest.approx(0.9)
    assert f08.values["min_recv_to_fwd_sec"] == 180.0
    assert f08.values["median_recv_to_fwd_sec"] == 240.0
    assert f08.values["no_earlier_receipt"] == 0
    assert f08.values["evidence_count"] == 6  # T07/T08 excluded at 09:08

    f10 = extract_candidate_features(cand, txs, as_of=_utc(9, 10))
    assert f10.values["circular_flow_indicator"] == 1
    # Canonicalized physical cycle A -> B -> C -> A counted once across both anchors.
    assert f10.values["circular_flow_count"] == 1
    assert f10.values["has_reverse_edge_24h"] == 0  # C->A is not direct reverse of A->B or B->C
    assert f10.values["evidence_count"] == 7  # T08 still excluded at 09:10


def test_later_unrelated_transfer_does_not_erase_earlier_relay_ratio():
    txs = _load_contract_csv("transfers.csv")[:6] + [
        # Unrelated transfer 3 hours later with no new inflow inside its 15-min window
        _tx("LATER", "A", "Z", _utc(12, 0), 10000),
    ]
    cand = CandidateInput("c-persist", ("A", "B"), tuple(t.transfer_id for t in txs), _utc(9, 8))
    feat = extract_candidate_features(cand, txs, as_of=_utc(12, 5))
    assert feat.values["forwarding_ratio"] == pytest.approx(0.9)
    assert feat.values["has_same_currency_inflow"] == 1


def test_tied_or_reversed_loop_rejected():
    txs = [
        _tx("T1", "P1", "A", _utc(9, 0), 1000000),
        _tx("T2", "A", "B", _utc(9, 3), 900000),
        _tx("T3", "B", "C", _utc(9, 8), 600000),
        _tx("T4", "C", "A", _utc(9, 8), 100000),  # Tied with T3 -> must NOT form loop
    ]
    cand = CandidateInput("c-tie", ("A", "B"), ("T1", "T2", "T3", "T4"), _utc(9, 8))
    feat = extract_candidate_features(cand, txs, as_of=_utc(9, 9))
    assert feat.values["circular_flow_indicator"] == 0
    assert feat.values["circular_flow_count"] == 0


def test_reverse_edge_and_self_transfer_exclusion():
    txs = [
        _tx("T1", "X", "A", _utc(8, 0), 500000),
        _tx("T2", "A", "X", _utc(8, 30), 400000),  # Reverse edge of T1 within 24h
        _tx("T3", "A", "A", _utc(8, 45), 999999),  # Self-transfer must be excluded
    ]
    cand = CandidateInput("c-rev", ("A",), ("T1", "T2", "T3"), _utc(8, 30))
    feat = extract_candidate_features(cand, txs, as_of=_utc(9, 0))
    assert feat.values["reverse_edge_count_24h"] == 1
    assert feat.values["has_reverse_edge_24h"] == 1
    # Self-transfer T3 must NOT affect sender/receiver/tx counts
    assert feat.values["incoming_tx_count"] == 1
    assert feat.values["outgoing_tx_count"] == 1
    assert feat.values["distinct_incoming_senders"] == 1
    assert feat.values["distinct_outgoing_receivers"] == 1


def test_multi_currency_and_unscaled_never_sum_across_currencies():
    mixed_txs = [
        _tx("M1", "P1", "A", _utc(9, 0), 10000, paid_currency="USD", paid_scale=2),
        _tx("M2", "A", "B", _utc(9, 3), 9000, paid_currency="INR", paid_scale=2),
    ]
    cand = CandidateInput("c-mixed", ("A",), ("M1", "M2"), _utc(9, 3))
    feat = extract_candidate_features(cand, mixed_txs, as_of=_utc(9, 5))
    assert feat.values["multi_currency_or_unscaled"] == 1
    assert feat.values["forwarding_ratio"] is None
    assert feat.values["has_same_currency_inflow"] == 0
    assert feat.values["log_max_paid_minor_norm"] is None
    assert feat.values["paid_to_median_anchor_ratio"] is None
    # Per-currency diagnostics kept separate without cross-currency summing.
    assert feat.per_currency_ratios["USD:scale=2"] == 0.0
    assert feat.per_currency_ratios["INR:scale=2"] is None
    assert any("Mixed currencies" in w for w in feat.warnings)

    unscaled_txs = [
        _tx("U1", "P1", "A", _utc(9, 0), 10000, paid_currency="USD", paid_scale=None),
        _tx("U2", "A", "B", _utc(9, 3), 9000, paid_currency="USD", paid_scale=None),
    ]
    ufeat = extract_candidate_features(
        CandidateInput("c-unscaled", ("A",), ("U1", "U2"), _utc(9, 3)),
        unscaled_txs,
        as_of=_utc(9, 5),
    )
    assert ufeat.values["multi_currency_or_unscaled"] == 1
    assert ufeat.values["forwarding_ratio"] is None
    assert ufeat.values["log_max_paid_minor_norm"] is None


def test_missing_receipt_to_forward_stays_none_not_zero():
    txs = [_tx("O1", "A", "B", _utc(9, 5), 500000)]
    feat = extract_candidate_features(
        CandidateInput("c-norecv", ("A",), ("O1",), _utc(9, 5)),
        txs,
        as_of=_utc(9, 6),
    )
    assert feat.values["min_recv_to_fwd_sec"] is None
    assert feat.values["median_recv_to_fwd_sec"] is None
    assert feat.values["no_earlier_receipt"] == 1
    vec = feature_vector(feat.values)
    assert math.isnan(vec[FEATURE_NAMES.index("min_recv_to_fwd_sec")])
    assert math.isnan(vec[FEATURE_NAMES.index("forwarding_ratio")])


def test_phase_d_key_bug_avoided_cross_currency_receipt():
    """Verify incoming flow is keyed by received currency/amount, not paid currency/amount."""
    txs = [
        # Sender paid USD 10000, receiver received INR 800000
        _tx(
            "FX1",
            "P1",
            "A",
            _utc(9, 0),
            10000,
            paid_currency="USD",
            paid_scale=2,
            received_minor=800000,
            received_currency="INR",
            received_scale=2,
        ),
        _tx("OUT1", "A", "B", _utc(9, 3), 400000, paid_currency="INR", paid_scale=2),
    ]
    feat = extract_candidate_features(
        CandidateInput("c-fx", ("A",), ("FX1", "OUT1"), _utc(9, 3)),
        txs,
        as_of=_utc(9, 5),
    )
    # Mixed currency detected on FX1 -> global scalar suppressed, per-currency INR uses 800000!
    # A never received USD (only paid side of FX1 was USD), so USD inflow is 0 -> ratio is None!
    assert feat.values["multi_currency_or_unscaled"] == 1
    assert feat.values["forwarding_ratio"] is None
    assert feat.per_currency_ratios["INR:scale=2"] == pytest.approx(0.5)
    assert feat.per_currency_ratios["USD:scale=2"] is None


def test_merchant_context_kept_visible_in_graph_rules():
    txs = _load_contract_csv("merchant.csv")
    cand = CandidateInput(
        "c-merchant",
        ("MERCHANT-01",),
        tuple(t.transfer_id for t in txs),
        _utc(9, 5),
    )
    res = rank_candidates([cand], txs, as_of=_utc(9, 5), method="rules")
    assert len(res.ranked) == 1
    entry = res.ranked[0]
    assert entry.contribution_method == "heuristic_rule_terms"
    assert sum(entry.feature_contributions.values()) == pytest.approx(entry.score)
    assert any("merchant settlement context" in e.lower() for e in entry.explanation)


# ---------------------------------------------------------------------------
# 2. Strict temporal leakage tests
# ---------------------------------------------------------------------------


def test_adding_future_transfers_produces_byte_identical_features_and_rankings():
    base_txs = _load_contract_csv("transfers.csv")[:6]  # T01..T06 up to 09:08
    # Future transfers: one occurred later, one occurred earlier but observed later!
    future_txs = [
        _tx("T07", "C", "A", _utc(9, 10), 100000),
        _tx("T08", "C", "X", _utc(9, 12), 500000),
        _tx("LATE1", "P9", "A", _utc(9, 1), 9999999, observed_at=_utc(9, 11)),
        _tx("LATE2", "B", "A", _utc(9, 2), 8888888, observed_at=_utc(9, 9)),
    ]
    cands = [
        CandidateInput("case-alpha", ("A", "B"), ("T01", "T02", "T03", "T04", "T05", "T06", "T07"), _utc(9, 8)),
    ]
    cutoff = _utc(9, 8)

    # Confirm filter excludes both future-occurred and late-observed transfers.
    assert [t.transfer_id for t in filter_visible_transfers(base_txs + future_txs, cutoff)] == [
        t.transfer_id for t in base_txs
    ]

    f_base = extract_candidate_features(cands[0], base_txs, as_of=cutoff)
    f_plus = extract_candidate_features(cands[0], base_txs + future_txs, as_of=cutoff)
    assert json.dumps(f_base.values, sort_keys=True) == json.dumps(f_plus.values, sort_keys=True)

    for method in ("sender_count", "rules", "model"):
        r_base = rank_candidates(cands, base_txs, as_of=cutoff, method=method, model_dir=Path("/nonexistent"))
        r_plus = rank_candidates(cands, base_txs + future_txs, as_of=cutoff, method=method, model_dir=Path("/nonexistent"))
        assert r_base.ranked == r_plus.ranked
        assert r_base.actual_method == r_plus.actual_method


def test_naive_timestamp_and_future_candidate_rejected():
    txs = _load_contract_csv("transfers.csv")[:6]
    naive = datetime(2026, 1, 1, 9, 8, 0)
    with pytest.raises(TemporalLeakageError):
        filter_visible_transfers(txs, naive)

    future_cand = CandidateInput("c-fut", ("A",), ("T05",), _utc(9, 10))
    with pytest.raises(TemporalLeakageError):
        extract_candidate_features(future_cand, txs, as_of=_utc(9, 8))


# ---------------------------------------------------------------------------
# 3. Strict prohibited-feature guard tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_name",
    [
        "sender_id",
        "receiver_id",
        "account_id",
        "from_bank",
        "to_account",
        "transfer_id",
        "source_row_id",
        "is_laundering",
        "label",
        "custom_label_v2",
        "pattern_id",
        "ring_id",
        "scenario_name",
        "complaint_outcome",
        "future_tx_count",
        "target_rank",
        "oracle_rank",
        "review_decision",
        "same_curr_ratio_in_50_125",
        "payment_format",
        "is_ach",
    ],
)
def test_prohibited_features_strictly_rejected(bad_name: str):
    with pytest.raises(ProhibitedFeatureError):
        validate_feature_names([bad_name])


def test_raw_account_id_renaming_leaves_features_identical():
    txs_a = _load_contract_csv("transfers.csv")[:6]
    txs_b = [
        _tx(
            t.transfer_id,
            f"00{t.sender_id}-renamed",
            f"00{t.receiver_id}-renamed",
            t.occurred_at,
            t.paid_minor,
        )
        for t in txs_a
    ]
    c_a = CandidateInput("case-1", ("A", "B"), tuple(t.transfer_id for t in txs_a), _utc(9, 8))
    c_b = CandidateInput(
        "case-1", ("00A-renamed", "00B-renamed"), tuple(t.transfer_id for t in txs_b), _utc(9, 8)
    )
    assert extract_candidate_features(c_a, txs_a, as_of=_utc(9, 8)).values == (
        extract_candidate_features(c_b, txs_b, as_of=_utc(9, 8)).values
    )


# ---------------------------------------------------------------------------
# 4. Identical candidate pool & deterministic tie-breaking tests
# ---------------------------------------------------------------------------


def test_deterministic_tie_breaking_across_baselines():
    txs = [
        _tx("A1", "P1", "X1", _utc(9, 0), 100000),
        _tx("A2", "P2", "X1", _utc(9, 1), 100000),
        _tx("B1", "P3", "X2", _utc(9, 0), 100000),
        _tx("B2", "P4", "X2", _utc(9, 1), 100000),
        _tx("C1", "P5", "X3", _utc(9, 0), 100000),
        _tx("C2", "P6", "X3", _utc(9, 1), 100000),
    ]
    # All have identical score (2 senders). Ties break by (first_alert_at ASC, case_id ASC).
    cands = [
        CandidateInput("case-z", ("X3",), ("C1", "C2"), _utc(9, 5)),
        CandidateInput("case-b", ("X2",), ("B1", "B2"), _utc(9, 4)),
        CandidateInput("case-a", ("X1",), ("A1", "A2"), _utc(9, 4)),
    ]
    for method in ("sender_count", "rules"):
        res = rank_candidates(cands, txs, as_of=_utc(9, 10), method=method)
        assert [r.case_id for r in res.ranked] == ["case-a", "case-b", "case-z"]
        assert [r.rank for r in res.ranked] == [1, 2, 3]

    # Reversed candidate order produces identical ranking.
    res_rev = rank_candidates(list(reversed(cands)), txs, as_of=_utc(9, 10), method="rules")
    assert [r.case_id for r in res_rev.ranked] == ["case-a", "case-b", "case-z"]


def test_reproducibility_under_shuffled_transfers():
    txs = _load_contract_csv("transfers.csv")
    cand = CandidateInput("c1", ("A", "B"), tuple(t.transfer_id for t in txs), _utc(9, 8))
    ref = rank_candidates([cand], txs, as_of=_utc(9, 10), method="rules")
    rng = random.Random(42)
    for _ in range(5):
        shuffled = list(txs)
        rng.shuffle(shuffled)
        got = rank_candidates([cand], shuffled, as_of=_utc(9, 10), method="rules")
        assert got.ranked == ref.ranked


# ---------------------------------------------------------------------------
# 5. Missing / corrupt / schema-mismatched model fallback tests
# ---------------------------------------------------------------------------


def test_missing_model_explicit_fallback_to_rules():
    txs = _load_contract_csv("transfers.csv")
    cand = CandidateInput("c1", ("A", "B"), tuple(t.transfer_id for t in txs), _utc(9, 8))
    res = rank_candidates(
        [cand],
        txs,
        as_of=_utc(9, 10),
        method="model",
        model_dir=Path("/does/not/exist/model"),
    )
    assert res.requested_method == "model"
    assert res.actual_method == "rules"
    assert res.model_available is False
    assert res.model_version == GraphRuleRanker.version
    assert res.fallback_used is True
    assert res.fallback_reason and "not found" in res.fallback_reason.lower()
    assert any("fell back to rules" in w.lower() for w in res.warnings)
    # Must match explicit rules ranking identically.
    rules_res = rank_candidates([cand], txs, as_of=_utc(9, 10), method="rules")
    assert res.ranked == rules_res.ranked


def test_corrupt_sha_and_schema_mismatch_fallbacks(tmp_path: Path):
    txs = _load_contract_csv("transfers.csv")
    cand = CandidateInput("c1", ("A", "B"), tuple(t.transfer_id for t in txs), _utc(9, 8))
    stub = _SyntheticTestBackend()

    # Case A: SHA-256 mismatch (tampered artifact file)
    tampered_dir = tmp_path / "tampered"
    tampered_dir.mkdir()
    artifact = tampered_dir / "model.txt"
    artifact.write_bytes(b'{"tampered": true}')
    meta = ModelMetadata(
        model_version="synth-v1",
        feature_names=FEATURE_NAMES,
        feature_schema_version=FEATURE_SCHEMA_VERSION,
        trained_at_utc=_utc(10, 0),
        data_source_label="synthetic-dev-fixture",
        is_synthetic_dev=True,
        library=stub.library_name,
        library_version=stub.library_version(),
        objective="binary",
        hyperparams={},
        seed=42,
        training_sha256="a" * 64,
        artifact_sha256="b" * 64,  # Wrong digest!
        artifact_filename="model.txt",
    )
    save_metadata(tampered_dir / "metadata.json", meta)
    res_tampered = rank_candidates(
        [cand], txs, as_of=_utc(9, 10), method="model", model_dir=tampered_dir, backend=stub
    )
    assert res_tampered.fallback_used is True
    assert res_tampered.actual_method == "rules"
    assert "sha-256 mismatch" in (res_tampered.fallback_reason or "").lower()

    # Case B: Feature schema version mismatch
    bad_schema_dir = tmp_path / "bad_schema"
    bad_schema_dir.mkdir()
    art_bytes = b"{}"
    (bad_schema_dir / "model.txt").write_bytes(art_bytes)
    bad_meta = meta.model_copy(
        update={
            "feature_schema_version": "ml-features-v999",
            "artifact_sha256": compute_sha256_bytes(art_bytes),
        }
    )
    save_metadata(bad_schema_dir / "metadata.json", bad_meta)
    res_schema = rank_candidates(
        [cand], txs, as_of=_utc(9, 10), method="model", model_dir=bad_schema_dir, backend=stub
    )
    assert res_schema.fallback_used is True
    assert res_schema.actual_method == "rules"
    assert "schema version mismatch" in (res_schema.fallback_reason or "").lower()

    # Case C: Corrupt metadata JSON
    corrupt_dir = tmp_path / "corrupt"
    corrupt_dir.mkdir()
    (corrupt_dir / "metadata.json").write_text("{not valid json", encoding="utf-8")
    res_corrupt = rank_candidates(
        [cand], txs, as_of=_utc(9, 10), method="model", model_dir=corrupt_dir, backend=stub
    )
    assert res_corrupt.fallback_used is True
    assert res_corrupt.actual_method == "rules"
    assert res_corrupt.fallback_reason is not None


def test_real_lightgbm_backend_honest_when_absent(tmp_path: Path):
    """Verify honest dependency error when lightgbm is unavailable (no silent fake model)."""
    backend = RealLightGBMBackend()
    if not is_lightgbm_available():
        with pytest.raises(LightGBMUnavailableError):
            backend.library_version()
        with pytest.raises(LightGBMUnavailableError):
            backend.fit([[1.0]], [0], groups=None, objective="binary", hyperparams={}, seed=42)
        # Also verify train_ranker fails cleanly without leaving partial output dirs.
        train, holdout = _synthetic_dev_splits()
        out_dir = tmp_path / "should_not_exist"
        with pytest.raises(LightGBMUnavailableError):
            train_ranker(
                train,
                holdout,
                out_dir=out_dir,
                model_version="real-lgbm-check",
                data_source_label="synthetic-dev-fixture",
                is_synthetic_dev=True,
                objective="binary",
                seed=42,
            )
        assert not out_dir.exists()
    else:
        assert isinstance(backend.library_version(), str)


# ---------------------------------------------------------------------------
# 6. Split leakage guards & SYNTHETIC dev fixture end-to-end trainer test
# ---------------------------------------------------------------------------


def _synthetic_feature_dict(*, circular: int, fwd: float | None) -> dict[str, float | int | None]:
    base: dict[str, float | int | None] = {name: 0 for name in FEATURE_NAMES}
    base.update(
        {
            "distinct_incoming_senders": 4 if circular else 1,
            "distinct_outgoing_receivers": 1,
            "incoming_tx_count": 4 if circular else 1,
            "outgoing_tx_count": 1,
            "forwarding_ratio": fwd,
            "has_same_currency_inflow": 0 if fwd is None else 1,
            "min_recv_to_fwd_sec": 180.0,
            "median_recv_to_fwd_sec": 240.0,
            "no_earlier_receipt": 0,
            "tx_velocity_per_min": 1.0,
            "circular_flow_indicator": circular,
            "circular_flow_count": circular,
            "hop1_neighbor_count": 2,
            "hop2_neighbor_count": 1,
            "in_to_out_tx_ratio_6h": 1.0,
            "log_max_paid_minor_norm": 8.0,
            "paid_to_median_anchor_ratio": 1.0,
            "evidence_count": 5,
            "anchor_count": 2,
            "hour_of_day_utc": 9,
        }
    )
    return base


def _synthetic_dev_splits() -> tuple[list[TrainingRecord], list[TrainingRecord]]:
    train = [
        TrainingRecord("tr-1", "g-1", _utc(8, 0), _utc(8, 59), _synthetic_feature_dict(circular=1, fwd=0.9), 1),
        TrainingRecord("tr-2", "g-1", _utc(8, 0), _utc(8, 59), _synthetic_feature_dict(circular=0, fwd=0.1), 0),
        TrainingRecord("tr-3", "g-2", _utc(9, 0), _utc(9, 59), _synthetic_feature_dict(circular=1, fwd=0.8), 1),
        TrainingRecord("tr-4", "g-2", _utc(9, 0), _utc(9, 59), _synthetic_feature_dict(circular=0, fwd=None), 0),
    ]
    holdout = [
        TrainingRecord("ho-1", "g-3", _utc(10, 0), _utc(10, 59), _synthetic_feature_dict(circular=1, fwd=0.95), 1),
        TrainingRecord("ho-2", "g-3", _utc(10, 0), _utc(10, 59), _synthetic_feature_dict(circular=0, fwd=0.2), 0),
    ]
    return train, holdout


def test_split_leakage_guards_reject_overlap_and_answer_keys():
    train, holdout = _synthetic_dev_splits()
    summary = validate_train_holdout_split(train, holdout, objective="binary")
    assert summary["train_rows"] == 4
    assert summary["holdout_rows"] == 2

    # Overlapping group_id
    bad_group = [
        TrainingRecord("ho-1", "g-1", _utc(10, 0), _utc(10, 59), holdout[0].features, 1),
        holdout[1],
    ]
    with pytest.raises(SplitLeakageError, match="group_id"):
        validate_train_holdout_split(train, bad_group)

    # Overlapping time window
    bad_window = [
        TrainingRecord("ho-1", "g-3", _utc(9, 30), _utc(10, 30), holdout[0].features, 1),
        holdout[1],
    ]
    with pytest.raises(SplitLeakageError, match="Temporal window"):
        validate_train_holdout_split(train, bad_window)

    # Prohibited answer key smuggled into features dict
    leaked_features = dict(train[0].features)
    leaked_features["is_laundering"] = 1
    bad_feat = [
        TrainingRecord("tr-1", "g-1", _utc(8, 0), _utc(8, 59), leaked_features, 1),
        *train[1:],
    ]
    with pytest.raises(ProhibitedFeatureError):
        validate_train_holdout_split(bad_feat, holdout)


def test_synthetic_dev_trainer_inference_contract_end_to_end(tmp_path: Path):
    """End-to-end contract test using SYNTHETIC dev data and explicit test-only stub backend."""
    train, holdout = _synthetic_dev_splits()
    stub = _SyntheticTestBackend()

    out_a = tmp_path / "run_a"
    out_b = tmp_path / "run_b"
    meta_a = train_ranker(
        train,
        holdout,
        out_dir=out_a,
        model_version="synth-dev-contract-v1",
        data_source_label="synthetic-dev-fixture",
        is_synthetic_dev=True,
        objective="binary",
        seed=42,
        backend=stub,
    )
    meta_b = train_ranker(
        list(reversed(train)),
        holdout,
        out_dir=out_b,
        model_version="synth-dev-contract-v1",
        data_source_label="synthetic-dev-fixture",
        is_synthetic_dev=True,
        objective="binary",
        seed=42,
        backend=stub,
    )
    # Reproducibility invariant: identical inputs (even reordered) -> identical digests.
    assert meta_a.training_sha256 == meta_b.training_sha256
    assert meta_a.artifact_sha256 == meta_b.artifact_sha256
    assert meta_a.is_synthetic_dev is True

    # Load back and rank live worked fixture via stub backend.
    txs = _load_contract_csv("transfers.csv")
    cands = [
        CandidateInput("c-loop", ("A", "B"), tuple(t.transfer_id for t in txs), _utc(9, 8)),
    ]
    res = rank_candidates(
        cands, txs, as_of=_utc(9, 10), method="model", model_dir=out_a, backend=stub
    )
    assert res.requested_method == "model"
    assert res.actual_method == "model"
    assert res.model_available is True
    assert res.fallback_used is False
    assert res.model_version == "synth-dev-contract-v1"
    assert any("SYNTHETIC" in w for w in res.warnings)
    # Non-LightGBM injected test stub must be honestly labeled, never misrepresented as LightGBM.
    assert res.ranked[0].contribution_method == "backend_pred_contrib"
    assert res.ranked[0].feature_contributions is not None
    assert set(res.ranked[0].feature_contributions.keys()) == set(FEATURE_NAMES)
    assert res.ranked[0].contrib_bias is not None

    # Also verify load_model_bundle directly accepts the valid bundle.
    loaded_meta, _model, _bk = load_model_bundle(out_a, backend=stub)
    assert loaded_meta.model_version == "synth-dev-contract-v1"
