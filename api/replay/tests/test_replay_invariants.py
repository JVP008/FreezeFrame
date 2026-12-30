"""Independent financial verification & invariant tests for replay simulation (AT-04 / SIM-01..04).

All expected values are derived independently from contracts/docs/SRS.md and contracts/docs/PRD.md
without reusing production formulas from api/replay/engine.py.
"""

from __future__ import annotations

import csv
import inspect
import io
import json
from datetime import UTC, datetime, timedelta, timezone
from fractions import Fraction
from pathlib import Path
from typing import Any

import duckdb
import pytest
from fastapi.testclient import TestClient

from api.app.ingestion import parse_custom_csv
from api.app.main import ROOT, app
from api.app.routes import replay as replay_route
from api.app.routes.dependencies import get_run_store
from api.replay.engine import Account, Example, IncompleteLedger, check_example, simulate
from api.shared.models import NormalizedTransfer

REPLAY = "/api/v1/replay"
RUNS = "/api/v1/runs"
FIXTURE_REPLAY_BYTES = (ROOT / "contracts/replay.json").read_bytes()
FIXTURE_CSV_BYTES = (ROOT / "contracts/transfers.csv").read_bytes()
FIXTURE_CSV_TEXT = FIXTURE_CSV_BYTES.decode("utf8")
API_EXAMPLES = json.loads((ROOT / "contracts/api_examples.json").read_text(encoding="utf8"))

IST = timezone(timedelta(hours=5, minutes=30))
EDT = timezone(timedelta(hours=-4))
JST = timezone(timedelta(hours=9))

OPENING_A = 200_000
DISPUTED_EACH = 250_000
DISPUTED_TOTAL = 4 * DISPUTED_EACH  # 1,000,000 paise (INR 10,000)
SYSTEM_TOTAL = OPENING_A + DISPUTED_TOTAL  # 1,200,000 paise (INR 12,000)
INFLOW_TO_B = 900_000  # T05: INR 9,000
T07_AMOUNT = 100_000  # C -> A: INR 1,000
T08_AMOUNT = 500_000  # C -> X: INR 5,000
T06_OCCURRED_AT = datetime(2026, 1, 1, 9, 8, tzinfo=UTC)
COMPLAINT_AT = datetime(2026, 1, 1, 9, 4, tzinfo=UTC)
END_AT = datetime(2026, 1, 1, 9, 13, tzinfo=UTC)


def _utc(minute: int, second: int = 0, microsecond: int = 0) -> datetime:
    return datetime(2026, 1, 1, 9, minute, second, microsecond, tzinfo=UTC)


def _iso_utc(minute: int, second: int = 0, microsecond: int = 0) -> str:
    return _utc(minute, second, microsecond).isoformat().replace("+00:00", "Z")


def _load_fixture() -> tuple[Example, list[NormalizedTransfer]]:
    example = Example.model_validate_json(FIXTURE_REPLAY_BYTES)
    parsed = parse_custom_csv(FIXTURE_CSV_BYTES, filename="transfers.csv")
    assert parsed.ok
    return example, parsed.transfers


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _independent_oracle(onward_paise: int, hold_at: datetime) -> dict[str, Any]:
    """First-principles dispute-v1 oracle derived directly from SRS SIM-03 and SIM-04."""
    hold_utc = hold_at.astimezone(UTC)
    blocked = T06_OCCURRED_AT >= hold_utc
    x = 0 if blocked else onward_paise

    if blocked:
        balances = {"A": 300_000, "B": 900_000, "C": 0, "X": 0}
        skipped = [
            {"transfer_id": "T06", "reason": "outgoing_hold"},
            {"transfer_id": "T07", "reason": "insufficient_funds"},
            {"transfer_id": "T08", "reason": "insufficient_funds"},
        ]
    else:
        balances = {
            "A": 300_000 + T07_AMOUNT,  # 400,000
            "B": INFLOW_TO_B - x,
            "C": x - T07_AMOUNT - T08_AMOUNT,
            "X": T08_AMOUNT,
        }
        skipped = []

    remaining_b = INFLOW_TO_B - x
    disputed_ratio = Fraction(DISPUTED_TOTAL, SYSTEM_TOTAL)  # 10,000 / 12,000 = 5/6
    exact_disputed_b = disputed_ratio * remaining_b
    est_disputed = round(exact_disputed_b)  # nearest paisa, ties to even
    est_legitimate = remaining_b - est_disputed
    low_bound = max(0, 700_000 - x)
    high_bound = min(INFLOW_TO_B, INFLOW_TO_B - x)

    return {
        "hold_at": hold_utc,
        "balances_paise": balances,
        "total_paise": SYSTEM_TOTAL,
        "disputed_exact": exact_disputed_b,
        "disputed_paise": est_disputed,
        "legitimate_paise": est_legitimate,
        "bounds_paise": [low_bound, high_bound],
        "skipped": skipped,
    }


def _assert_scenario_invariants(scenario: dict[str, Any], onward_paise: int) -> None:
    """Assert exact paise conservation, non-negativity, strict ints, and step-by-step history."""
    assert _is_strict_int(scenario["total_paise"])
    assert scenario["total_paise"] == SYSTEM_TOTAL
    assert _is_strict_int(scenario["disputed_paise"])
    assert _is_strict_int(scenario["legitimate_paise"])

    balances = scenario["balances_paise"]
    assert set(balances.keys()) == {"A", "B", "C", "X"}
    for acct, bal in balances.items():
        assert _is_strict_int(bal), f"Balance for {acct} is not strict int: {bal!r}"
        assert bal >= 0, f"Negative balance for {acct}: {bal}"
    assert sum(balances.values()) == SYSTEM_TOTAL

    low, high = scenario["bounds_paise"]
    assert _is_strict_int(low) and _is_strict_int(high)
    assert 0 <= low <= high <= balances["B"]
    assert low <= scenario["disputed_paise"] <= high
    assert scenario["disputed_paise"] + scenario["legitimate_paise"] == balances["B"]
    assert balances["B"] - high <= scenario["legitimate_paise"] <= balances["B"] - low

    # Step-by-step history conservation from opening balance (INR 2,000 = 200,000 paise)
    running_total = OPENING_A
    disputed_ids = {"T01", "T02", "T03", "T04"}
    assert len(scenario["history"]) == 8
    recorded_skips = []
    for step in scenario["history"]:
        assert _is_strict_int(step["amount_paise"])
        if step["transfer_id"] == "T06":
            assert step["amount_paise"] == onward_paise
        if step["transfer_id"] in disputed_ids and step["skipped_reason"] is None:
            running_total += step["amount_paise"]
        step_balances = step["balances_paise"]
        assert set(step_balances.keys()) == {"A", "B", "C", "X"}
        assert all(_is_strict_int(v) and v >= 0 for v in step_balances.values())
        assert sum(step_balances.values()) == running_total
        if step["skipped_reason"] is not None:
            recorded_skips.append(
                {"transfer_id": step["transfer_id"], "reason": step["skipped_reason"]}
            )
    assert running_total == SYSTEM_TOTAL
    assert scenario["history"][-1]["balances_paise"] == balances
    assert scenario["skipped"] == recorded_skips


def _normalize_json_timestamps(payload: Any) -> Any:
    """Recursively normalize ISO timestamps so 'Z' and '+00:00' compare as equal instants."""
    if isinstance(payload, dict):
        return {k: _normalize_json_timestamps(v) for k, v in payload.items()}
    if isinstance(payload, list):
        return [_normalize_json_timestamps(v) for v in payload]
    if isinstance(payload, str):
        try:
            dt = datetime.fromisoformat(payload.replace("Z", "+00:00"))
            if dt.tzinfo is not None:
                return dt.astimezone(UTC).isoformat()
        except ValueError:
            pass
    return payload


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("FREEZEFRAME_DB", str(tmp_path / "isolated.duckdb"))
    with TestClient(app) as session:
        yield session


# ---------------------------------------------------------------------------
# 1. Opening balances & fixture / contract verification
# ---------------------------------------------------------------------------


def test_opening_balances_match_dispute_v1_spec():
    example, rows = _load_fixture()
    assert example.example_id == "dispute-v1"
    assert example.currency == "INR"
    assert example.opening_paise == {"A": 200_000, "B": 0, "C": 0}
    assert example.complaint_at == COMPLAINT_AT
    assert example.end_at == END_AT
    assert example.disputed_ids == ["T01", "T02", "T03", "T04"]
    assert example.expected_ids == [f"T0{i}" for i in range(1, 9)]
    assert len(rows) == 8
    assert [r.paid_minor for r in rows] == [
        250_000,
        250_000,
        250_000,
        250_000,
        900_000,
        600_000,
        100_000,
        500_000,
    ]
    # Confirm check_example accepts the unmodified canonical fixture.
    check_example(example, rows)


def test_contract_api_examples_exact_match(client: TestClient):
    replay_examples = API_EXAMPLES["endpoints"]["POST /api/v1/replay"]
    for name in ("default_reset", "edited_7200_inr"):
        case = replay_examples[name]
        resp = client.post(REPLAY, json=case["request"])
        assert resp.status_code == case["status_code"]
        assert _normalize_json_timestamps(resp.json()) == _normalize_json_timestamps(
            case["response"]
        )


@pytest.mark.parametrize(
    "mutator",
    [
        lambda ex: ex.model_copy(update={"opening_paise": {"A": 199_999, "B": 0, "C": 0}}),
        lambda ex: ex.model_copy(update={"opening_paise": {"A": 200_000, "B": 1, "C": 0}}),
        lambda ex: ex.model_copy(update={"opening_paise": {"A": 200_000, "B": 0, "C": 1}}),
        lambda ex: ex.model_copy(update={"opening_paise": {"A": 200_000, "B": 0}}),
        lambda ex: ex.model_copy(
            update={"opening_paise": {"A": 200_000, "B": 0, "C": 0, "D": 0}}
        ),
        lambda ex: ex.model_copy(update={"currency": "USD"}),
        lambda ex: ex.model_copy(update={"example_id": "dispute-v2"}),
        lambda ex: ex.model_copy(update={"disputed_ids": ["T01", "T02", "T03"]}),
        lambda ex: ex.model_copy(update={"disputed_ids": ["T01", "T02", "T03", "T05"]}),
        lambda ex: ex.model_copy(update={"expected_ids": [f"T0{i}" for i in range(1, 8)]}),
    ],
)
def test_check_example_rejects_invalid_opening_and_manifest(mutator):
    example, rows = _load_fixture()
    with pytest.raises(IncompleteLedger):
        check_example(mutator(example), rows)


# ---------------------------------------------------------------------------
# 2. Exact monetary conservation across ALL hold scenarios
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "onward",
    [
        600_000,
        600_001,
        600_002,
        600_003,
        600_004,
        600_005,
        600_006,
        600_009,
        654_321,
        700_000,
        720_000,
        750_000,
        799_999,
        850_000,
        899_991,
        899_997,
        899_998,
        899_999,
        900_000,
    ],
)
@pytest.mark.parametrize(
    "early_min,late_min",
    [
        (4, 8),  # complaint_at vs exact T06 (both block T06)
        (5, 9),  # default SRS comparison
        (5, 13),  # default early vs ledger end_at
        (8, 10),  # exact T06 vs T07
        (9, 12),  # both after T06 (no skips in either)
        (10, 13),  # T07 vs end_at (no skips in either)
    ],
)
def test_conservation_and_oracle_across_hold_matrix(
    client: TestClient, onward: int, early_min: int, late_min: int
):
    payload = {
        "onward_amount_paise": onward,
        "hold_times": [_iso_utc(early_min), _iso_utc(late_min)],
    }
    resp = client.post(REPLAY, json=payload)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["available"] is True
    assert body["onward_amount_paise"] == onward

    expected_early = _independent_oracle(onward, _utc(early_min))
    expected_late = _independent_oracle(onward, _utc(late_min))

    for actual, expected in zip(body["scenarios"], (expected_early, expected_late), strict=True):
        _assert_scenario_invariants(actual, onward)
        assert actual["balances_paise"] == expected["balances_paise"]
        assert actual["disputed_paise"] == expected["disputed_paise"]
        assert actual["legitimate_paise"] == expected["legitimate_paise"]
        assert actual["bounds_paise"] == expected["bounds_paise"]
        assert actual["skipped"] == expected["skipped"]

    assert (
        body["disputed_difference_paise"]
        == expected_early["disputed_paise"] - expected_late["disputed_paise"]
    )
    assert (
        body["legitimate_difference_paise"]
        == expected_early["legitimate_paise"] - expected_late["legitimate_paise"]
    )
    assert (
        body["disputed_difference_paise"] + body["legitimate_difference_paise"]
        == expected_early["balances_paise"]["B"] - expected_late["balances_paise"]["B"]
    )


# ---------------------------------------------------------------------------
# 3 & 4. Hand-calculated SRS table, bounds, rounding ties, legitimate impact
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "label,onward,hold_min,bal_b,low,high,disputed,legitimate,bal_c,bal_a,bal_x",
    [
        # SRS Section 4 SIM-03 / SIM-04 hand-computed table rows (in paise)
        ("early_6000", 600_000, 5, 900_000, 700_000, 900_000, 750_000, 150_000, 0, 300_000, 0),
        ("early_7200", 720_000, 5, 900_000, 700_000, 900_000, 750_000, 150_000, 0, 300_000, 0),
        ("early_9000", 900_000, 5, 900_000, 700_000, 900_000, 750_000, 150_000, 0, 300_000, 0),
        ("late_6000", 600_000, 9, 300_000, 100_000, 300_000, 250_000, 50_000, 0, 400_000, 500_000),
        ("late_7200", 720_000, 9, 180_000, 0, 180_000, 150_000, 30_000, 120_000, 400_000, 500_000),
        ("late_9000", 900_000, 9, 0, 0, 0, 0, 0, 300_000, 400_000, 500_000),
        # Lower bound clamps to zero exactly at x = 700,000
        ("late_7000", 700_000, 9, 200_000, 0, 200_000, 166_667, 33_333, 100_000, 400_000, 500_000),
        ("late_6999_99", 699_999, 9, 200_001, 1, 200_001, 166_668, 33_333, 99_999, 400_000, 500_000),
    ],
)
def test_hand_calculated_srs_table_rows(
    label: str,
    onward: int,
    hold_min: int,
    bal_b: int,
    low: int,
    high: int,
    disputed: int,
    legitimate: int,
    bal_c: int,
    bal_a: int,
    bal_x: int,
):
    example, rows = _load_fixture()
    res = simulate(example, rows, onward, _utc(hold_min))
    _assert_scenario_invariants(res, onward)
    assert res["balances_paise"] == {"A": bal_a, "B": bal_b, "C": bal_c, "X": bal_x}, label
    assert res["bounds_paise"] == [low, high], label
    assert res["disputed_paise"] == disputed, label
    assert res["legitimate_paise"] == legitimate, label


@pytest.mark.parametrize(
    "onward,remaining_b,exact_num,expected_disputed,expected_legit",
    [
        # 5 * remaining / 6 hits exact .5 when remaining % 6 == 3 -> round half to even
        (600_003, 299_997, 1_499_985, 249_998, 49_999),  # 249997.5 -> 249998 (even up)
        (600_009, 299_991, 1_499_955, 249_992, 49_999),  # 249992.5 -> 249992 (even down)
        (899_997, 3, 15, 2, 1),  # 2.5 -> 2 (even down)
        (899_991, 9, 45, 8, 1),  # 7.5 -> 8 (even up)
        # Non-half repeating fractions
        (600_001, 299_999, 1_499_995, 249_999, 50_000),  # 249999.1666... -> 249999
        (600_002, 299_998, 1_499_990, 249_998, 50_000),  # 249998.3333... -> 249998
        (600_004, 299_996, 1_499_980, 249_997, 49_999),  # 249996.6666... -> 249997
        (600_005, 299_995, 1_499_975, 249_996, 49_999),  # 249995.8333... -> 249996
    ],
)
def test_proportional_rounding_ties_to_even_and_zero_drift(
    client: TestClient,
    onward: int,
    remaining_b: int,
    exact_num: int,
    expected_disputed: int,
    expected_legit: int,
):
    assert Fraction(exact_num, 6) == Fraction(5 * remaining_b, 6)
    resp = client.post(REPLAY, json={"onward_amount_paise": onward})
    assert resp.status_code == 200
    late = resp.json()["scenarios"][1]
    assert late["balances_paise"]["B"] == remaining_b
    assert late["disputed_paise"] == expected_disputed
    assert late["legitimate_paise"] == expected_legit
    assert late["disputed_paise"] + late["legitimate_paise"] == remaining_b
    assert late["bounds_paise"][0] <= late["disputed_paise"] <= late["bounds_paise"][1]


def test_account_send_exact_rational_conservation_across_multi_hop():
    """Verify Account.send conserves exact Fraction disputed sum without rounding drift."""
    a = Account(balance=1_200_000, disputed=Fraction(1_000_000), minimum=1_000_000, maximum=1_000_000)
    b, c, x = Account(), Account(), Account()

    a.send(b, 900_000)
    b.send(c, 600_001)  # introduces fractional disputed share with denominator 6
    c.send(a, 100_000)
    c.send(x, 500_000)

    accounts = (a, b, c, x)
    assert sum(acc.balance for acc in accounts) == 1_200_000
    assert sum(acc.disputed for acc in accounts) == Fraction(1_000_000)
    for acc in accounts:
        assert isinstance(acc.disputed, Fraction)
        assert 0 <= acc.minimum <= acc.disputed <= acc.maximum <= acc.balance


# ---------------------------------------------------------------------------
# 5. Blocked transactions & cascading downstream skipped transactions
# ---------------------------------------------------------------------------


def test_blocked_t06_cascades_to_t07_and_t08_insufficient_funds(client: TestClient):
    resp = client.post(REPLAY, json={"onward_amount_paise": 720_000})
    assert resp.status_code == 200
    early, late = resp.json()["scenarios"]

    assert early["skipped"] == [
        {"transfer_id": "T06", "reason": "outgoing_hold"},
        {"transfer_id": "T07", "reason": "insufficient_funds"},
        {"transfer_id": "T08", "reason": "insufficient_funds"},
    ]
    for step in early["history"][5:]:
        assert step["balances_paise"] == {"A": 300_000, "B": 900_000, "C": 0, "X": 0}
        assert step["skipped_reason"] is not None
    # T06 history records the edited amount even when blocked
    assert early["history"][5]["amount_paise"] == 720_000

    assert late["skipped"] == []
    assert all(step["skipped_reason"] is None for step in late["history"])
    assert late["history"][5]["balances_paise"] == {"A": 300_000, "B": 180_000, "C": 720_000, "X": 0}
    assert late["history"][6]["balances_paise"] == {"A": 400_000, "B": 180_000, "C": 620_000, "X": 0}
    assert late["history"][7]["balances_paise"] == {"A": 400_000, "B": 180_000, "C": 120_000, "X": 500_000}


# ---------------------------------------------------------------------------
# 6. Freeze-time changes, edge timestamps, and non-UTC offsets
# ---------------------------------------------------------------------------


def test_default_hold_comparison_matches_srs_and_readme(client: TestClient):
    body = client.post(REPLAY, json={}).json()
    assert body["disputed_difference_paise"] == 500_000  # INR 5,000
    assert body["legitimate_difference_paise"] == 100_000  # INR 1,000
    assert body["scenarios"][0]["hold_at"] == "2026-01-01T09:05:00+00:00"
    assert body["scenarios"][1]["hold_at"] == "2026-01-01T09:09:00+00:00"


@pytest.mark.parametrize(
    "hold_pair,early_blocks_t06,late_blocks_t06",
    [
        # Exact complaint_at and exact T06 (inclusive hold at T06)
        ([_iso_utc(4), _iso_utc(8)], True, True),
        # Exact complaint_at and exact end_at
        ([_iso_utc(4), _iso_utc(13)], True, False),
        # Microsecond boundary directly straddling T06 (09:08:00.000000Z)
        ([_iso_utc(8), _iso_utc(8, 0, 1)], True, False),
        ([_iso_utc(7, 59, 999_999), _iso_utc(8)], True, True),
        # Exact T07 and exact T08 (neither blocks T06)
        ([_iso_utc(10), _iso_utc(12)], False, False),
        # Non-UTC offsets representing 09:05Z and 09:09Z
        (["2026-01-01T14:35:00+05:30", "2026-01-01T14:39:00+05:30"], True, False),
        (["2026-01-01T05:05:00-04:00", "2026-01-01T05:09:00-04:00"], True, False),
        (["2026-01-01T18:05:00+09:00", "2026-01-01T18:09:00+09:00"], True, False),
        # Mixed offsets across the two holds: 14:38+05:30 == 09:08Z (blocks T06), 05:08:01-04:00 == 09:08:01Z
        (["2026-01-01T14:38:00+05:30", "2026-01-01T05:08:01-04:00"], True, False),
    ],
)
def test_edge_hold_timestamps_and_timezone_normalization(
    client: TestClient, hold_pair: list[str], early_blocks_t06: bool, late_blocks_t06: bool
):
    resp = client.post(REPLAY, json={"hold_times": hold_pair})
    assert resp.status_code == 200, resp.text
    early, late = resp.json()["scenarios"]

    assert early["hold_at"].endswith("+00:00")
    assert late["hold_at"].endswith("+00:00")
    assert bool(early["skipped"]) is early_blocks_t06
    assert bool(late["skipped"]) is late_blocks_t06

    if early_blocks_t06 and not late_blocks_t06:
        assert resp.json()["disputed_difference_paise"] == 500_000
        assert resp.json()["legitimate_difference_paise"] == 100_000
    else:
        assert resp.json()["disputed_difference_paise"] == 0
        assert resp.json()["legitimate_difference_paise"] == 0


@pytest.mark.parametrize(
    "bad_holds",
    [
        [_iso_utc(0), _iso_utc(9)],  # before complaint_at (at first transfer)
        [_iso_utc(3, 59, 999_999), _iso_utc(9)],  # 1us before complaint_at
        [_iso_utc(5), _iso_utc(13, 0, 1)],  # 1us after end_at
        [_iso_utc(5), _iso_utc(5)],  # equal timestamps
        ["2026-01-01T09:05:00Z", "2026-01-01T14:35:00+05:30"],  # equal instants, different offsets
        [_iso_utc(9), _iso_utc(5)],  # decreasing timestamps
        ["2026-01-01T14:39:00+05:30", "2026-01-01T09:05:00Z"],  # decreasing across offsets
        ["2026-01-01T09:05:00", _iso_utc(9)],  # naive early
        [_iso_utc(5), "2026-01-01T09:09:00"],  # naive late
        ["2026-01-01T09:05:00", "2026-01-01T09:09:00"],  # both naive
        [_iso_utc(5)],  # wrong length (1)
        [_iso_utc(5), _iso_utc(9), _iso_utc(10)],  # wrong length (3)
        [],  # wrong length (0)
        ["not-a-timestamp", _iso_utc(9)],
    ],
)
def test_invalid_hold_timestamps_rejected_422(client: TestClient, bad_holds: list[str]):
    resp = client.post(REPLAY, json={"hold_times": bad_holds})
    assert resp.status_code == 422, f"Expected 422 for {bad_holds}, got {resp.status_code}"


def test_direct_simulate_non_utc_offsets_match_utc():
    example, rows = _load_fixture()
    utc_res = simulate(example, rows, 720_000, _utc(8))
    ist_res = simulate(example, rows, 720_000, datetime(2026, 1, 1, 14, 38, tzinfo=IST))
    edt_res = simulate(example, rows, 720_000, datetime(2026, 1, 1, 5, 8, tzinfo=EDT))
    jst_res = simulate(example, rows, 720_000, datetime(2026, 1, 1, 18, 8, tzinfo=JST))
    for alt in (ist_res, edt_res, jst_res):
        assert alt["balances_paise"] == utc_res["balances_paise"]
        assert alt["disputed_paise"] == utc_res["disputed_paise"]
        assert alt["legitimate_paise"] == utc_res["legitimate_paise"]
        assert alt["bounds_paise"] == utc_res["bounds_paise"]
        assert alt["skipped"] == utc_res["skipped"]
        assert alt["history"] == utc_res["history"]


# ---------------------------------------------------------------------------
# 7. Editable onward payment (INR 7,200 + boundaries + invalid types)
# ---------------------------------------------------------------------------


def test_editable_7200_inr_example_matches_prd_and_srs(client: TestClient):
    resp = client.post(REPLAY, json={"onward_amount_paise": 720_000})
    assert resp.status_code == 200
    body = resp.json()
    early, late = body["scenarios"]
    assert early["balances_paise"] == {"A": 300_000, "B": 900_000, "C": 0, "X": 0}
    assert early["disputed_paise"] == 750_000
    assert early["legitimate_paise"] == 150_000
    assert early["bounds_paise"] == [700_000, 900_000]
    assert late["balances_paise"] == {"A": 400_000, "B": 180_000, "C": 120_000, "X": 500_000}
    assert late["disputed_paise"] == 150_000
    assert late["legitimate_paise"] == 30_000
    assert late["bounds_paise"] == [0, 180_000]
    assert body["disputed_difference_paise"] == 600_000
    assert body["legitimate_difference_paise"] == 120_000


@pytest.mark.parametrize(
    "invalid_amount",
    [
        0,
        1,
        599_999,
        900_001,
        -1,
        -600_000,
        600_000.0,
        600_000.5,
        720_000.0,
        True,
        False,
        "720000",
        "600000",
        None,
        10**18,
        10**100,
    ],
)
def test_route_rejects_out_of_range_and_non_strict_int_amounts(
    client: TestClient, invalid_amount: Any
):
    resp = client.post(REPLAY, json={"onward_amount_paise": invalid_amount})
    assert resp.status_code == 422, f"Expected 422 for {invalid_amount!r}, got {resp.status_code}"


def test_route_rejects_unknown_example_id_and_extra_fields(client: TestClient):
    assert client.post(REPLAY, json={"example_id": "other"}).status_code == 422
    assert client.post(REPLAY, json={"extra": 123}).status_code == 422
    assert client.post(REPLAY, json={"opening_paise": {"A": 0}}).status_code == 422


# ---------------------------------------------------------------------------
# 8. Reset behavior & zero cross-call mutable state leakage
# ---------------------------------------------------------------------------


def test_reset_returns_identical_state_after_custom_runs(client: TestClient):
    baseline = client.post(REPLAY, json={}).json()

    # Exercise several diverse custom configurations
    for req in (
        {"onward_amount_paise": 720_000},
        {"onward_amount_paise": 900_000},
        {"onward_amount_paise": 654_321, "hold_times": [_iso_utc(8), _iso_utc(12)]},
        {"hold_times": ["2026-01-01T14:34:00+05:30", "2026-01-01T14:43:00+05:30"]},
        {"onward_amount_paise": -1},  # rejected 422
    ):
        client.post(REPLAY, json=req)

    reset = client.post(REPLAY, json={}).json()
    assert reset == baseline
    assert (ROOT / "contracts/transfers.csv").read_bytes() == FIXTURE_CSV_BYTES
    assert (ROOT / "contracts/replay.json").read_bytes() == FIXTURE_REPLAY_BYTES


def test_direct_simulate_is_pure_and_returns_fresh_dicts():
    example, rows = _load_fixture()
    first = simulate(example, rows, 720_000, _utc(5))
    snapshot = json.dumps(first, default=str, sort_keys=True)

    # Mutate returned nested structures aggressively
    first["balances_paise"]["B"] = -999
    first["bounds_paise"][0] = -1
    first["skipped"].clear()
    first["history"][0]["balances_paise"]["A"] = 0

    second = simulate(example, rows, 720_000, _utc(5))
    assert json.dumps(second, default=str, sort_keys=True) == snapshot


# ---------------------------------------------------------------------------
# 9. Missing transaction history / empty or corrupted fixture inputs
# ---------------------------------------------------------------------------


def _write_fixtures(target: Path, manifest: str | None, ledger: str | None) -> None:
    if manifest is not None:
        (target / "replay.json").write_text(manifest, encoding="utf8")
    if ledger is not None:
        (target / "transfers.csv").write_text(ledger, encoding="utf8")


def _corrupt_csv(row_id: str, column: str, new_value: str) -> str:
    reader = csv.DictReader(io.StringIO(FIXTURE_CSV_TEXT))
    rows = list(reader)
    for row in rows:
        if row["transfer_id"] == row_id:
            row[column] = new_value
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=reader.fieldnames or [])
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue()


@pytest.mark.parametrize(
    "case_name,manifest,ledger",
    [
        ("missing_manifest", None, FIXTURE_CSV_TEXT),
        ("missing_ledger", FIXTURE_REPLAY_BYTES.decode("utf8"), None),
        ("empty_manifest", "", FIXTURE_CSV_TEXT),
        ("invalid_json_manifest", "{not json", FIXTURE_CSV_TEXT),
        ("empty_ledger", FIXTURE_REPLAY_BYTES.decode("utf8"), ""),
        (
            "header_only_ledger",
            FIXTURE_REPLAY_BYTES.decode("utf8"),
            FIXTURE_CSV_TEXT.splitlines()[0] + "\n",
        ),
        (
            "missing_t08",
            FIXTURE_REPLAY_BYTES.decode("utf8"),
            "\n".join(FIXTURE_CSV_TEXT.splitlines()[:-1]) + "\n",
        ),
        (
            "missing_t01",
            FIXTURE_REPLAY_BYTES.decode("utf8"),
            "\n".join([FIXTURE_CSV_TEXT.splitlines()[0], *FIXTURE_CSV_TEXT.splitlines()[2:]]) + "\n",
        ),
        (
            "duplicate_row",
            FIXTURE_REPLAY_BYTES.decode("utf8"),
            FIXTURE_CSV_TEXT.strip() + "\n" + FIXTURE_CSV_TEXT.splitlines()[1] + "\n",
        ),
        (
            "altered_t06_amount",
            FIXTURE_REPLAY_BYTES.decode("utf8"),
            _corrupt_csv("T06", "amount_paise", "700000"),
        ),
        (
            "non_inr_currency",
            FIXTURE_REPLAY_BYTES.decode("utf8"),
            _corrupt_csv("T05", "currency", "USD"),
        ),
        (
            "corrupted_amount_text",
            FIXTURE_REPLAY_BYTES.decode("utf8"),
            _corrupt_csv("T05", "amount_paise", "abc"),
        ),
        (
            "missing_opening_paise",
            json.dumps(
                {
                    k: v
                    for k, v in json.loads(FIXTURE_REPLAY_BYTES).items()
                    if k != "opening_paise"
                }
            ),
            FIXTURE_CSV_TEXT,
        ),
        (
            "missing_disputed_ids",
            json.dumps(
                {
                    k: v
                    for k, v in json.loads(FIXTURE_REPLAY_BYTES).items()
                    if k != "disputed_ids"
                }
            ),
            FIXTURE_CSV_TEXT,
        ),
        (
            "wrong_opening_balance",
            json.dumps({**json.loads(FIXTURE_REPLAY_BYTES), "opening_paise": {"A": 0, "B": 0, "C": 0}}),
            FIXTURE_CSV_TEXT,
        ),
    ],
)
def test_missing_or_corrupted_inputs_return_unavailable(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case_name: str,
    manifest: str | None,
    ledger: str | None,
):
    fixture_dir = tmp_path / case_name
    fixture_dir.mkdir()
    _write_fixtures(fixture_dir, manifest, ledger)
    monkeypatch.setattr(replay_route, "FIXTURES", fixture_dir)

    resp = client.post(REPLAY, json={})
    assert resp.status_code == 200, f"{case_name}: {resp.text}"
    body = resp.json()
    assert body["available"] is False, case_name
    assert isinstance(body["reason"], str) and body["reason"].strip(), case_name
    assert body["scenarios"] == [], case_name


# ---------------------------------------------------------------------------
# 10. Isolation from actual uploaded investigation data & DuckDB
# ---------------------------------------------------------------------------


def _snapshot_duckdb(db_path: Path) -> dict[str, list[tuple[Any, ...]]]:
    with duckdb.connect(str(db_path), read_only=True) as db:
        tables = [r[0] for r in db.execute("SHOW TABLES").fetchall()]
        return {table: db.execute(f'SELECT * FROM "{table}"').fetchall() for table in sorted(tables)}


def test_replay_never_reads_or_mutates_duckdb_runs_or_transfers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    db_path = tmp_path / "isolation_check.duckdb"
    monkeypatch.setenv("FREEZEFRAME_DB", str(db_path))

    # Static check: replay route and engine must not import duckdb or depend on run store.
    route_src = inspect.getsource(replay_route)
    assert "duckdb" not in route_src
    assert "get_run_store" not in route_src

    custom_csv = "\n".join(
        [
            "transfer_id,sender_id,receiver_id,occurred_at,amount_paise,currency,observed_at",
            "Z1,S1,M1,2026-02-01T10:00:00Z,500000,INR,2026-02-01T10:00:00Z",
            "Z2,M1,M2,2026-02-01T10:02:00Z,450000,INR,2026-02-01T10:02:00Z",
            "Z3,M2,M3,2026-02-01T10:05:00Z,300000,INR,2026-02-01T10:05:00Z",
        ]
    )

    with TestClient(app) as session:
        up = session.post(RUNS, files={"file": ("custom.csv", custom_csv, "text/csv")})
        assert up.status_code == 202
        run_id = up.json()["run_id"]
        cases_before = session.get(f"{RUNS}/{run_id}/cases").json()

        db_before = _snapshot_duckdb(db_path)
        assert "runs" in db_before and len(db_before["runs"]) == 1
        assert "transfers" in db_before and len(db_before["transfers"]) == 3

        # Run default, custom, boundary, and invalid replay requests
        for payload in (
            {},
            {"onward_amount_paise": 720_000},
            {"onward_amount_paise": 900_000, "hold_times": [_iso_utc(4), _iso_utc(13)]},
            {"onward_amount_paise": 599_999},
        ):
            session.post(REPLAY, json=payload)

        db_after = _snapshot_duckdb(db_path)
        assert db_after == db_before
        cases_after = session.get(f"{RUNS}/{run_id}/cases").json()
        assert cases_after == cases_before

        # Even if get_run_store fails completely, replay remains available and isolated.
        def _boom():
            raise RuntimeError("DuckDB must not be touched by replay")

        app.dependency_overrides[get_run_store] = _boom
        try:
            r = session.post(REPLAY, json={"onward_amount_paise": 720_000})
            assert r.status_code == 200
            assert r.json()["available"] is True
        finally:
            app.dependency_overrides[get_run_store] = lambda: app.state.run_store


# ---------------------------------------------------------------------------
# 11. Disclaimer & fixture semantics check
# ---------------------------------------------------------------------------


def test_disclaimer_labels_fictional_fixture_and_never_claims_recovery(client: TestClient):
    body = client.post(REPLAY, json={}).json()
    assert body["example_id"] == "dispute-v1"
    assert body["currency"] == "INR"
    assert body["account"] == "B"

    assumptions_text = " ".join(body["assumptions"]).lower()
    assert "fictional" in assumptions_text
    assert "no actual hold or recovery" in assumptions_text
    assert "proportional mixing" in assumptions_text
    assert "bounds apply to b alone" in assumptions_text

    # Walk all response keys and ensure no field falsely implies real recovery or frozen funds.
    def _all_keys(obj: Any) -> set[str]:
        if isinstance(obj, dict):
            keys = set(obj.keys())
            for v in obj.values():
                keys |= _all_keys(v)
            return keys
        if isinstance(obj, list):
            keys: set[str] = set()
            for item in obj:
                keys |= _all_keys(item)
            return keys
        return set()

    forbidden_substrings = ("recovered", "recovery", "actual_hold", "frozen", "seized")
    all_keys = {k.lower() for k in _all_keys(body)}
    for bad in forbidden_substrings:
        assert not any(bad in k for k in all_keys), f"Misleading key matching '{bad}': {all_keys}"


# ---------------------------------------------------------------------------
# 12. Direct engine defense-in-depth findings (documented, NOT reachable via HTTP)
# ---------------------------------------------------------------------------


@pytest.mark.xfail(
    strict=True,
    reason=(
        "DEFECT-1 api/replay/engine.py:156,173: simulate() raises UnboundLocalError on empty rows "
        "because `balances` is only assigned inside the loop. Unreachable via HTTP because "
        "check_example() rejects empty rows first."
    ),
)
def test_engine_empty_rows_raises_domain_error_not_unbound_local():
    example, _ = _load_fixture()
    with pytest.raises(IncompleteLedger):
        simulate(example, [], 600_000, _utc(5))


@pytest.mark.xfail(
    strict=True,
    reason=(
        "DEFECT-2a api/replay/engine.py:124-179: simulate() lacks strict int validation on "
        "`amount`; float 600000.5 produces float legitimate_paise=49999.5, violating paise-exact "
        "integer arithmetic. Unreachable via HTTP because ReplayInput enforces strict=True int."
    ),
)
def test_engine_direct_rejects_float_amount():
    example, rows = _load_fixture()
    with pytest.raises((TypeError, ValueError, IncompleteLedger)):
        simulate(example, rows, 600_000.5, _utc(9))  # type: ignore[arg-type]


@pytest.mark.xfail(
    strict=True,
    reason=(
        "DEFECT-2b api/replay/engine.py:124-179: simulate() accepts bool `True` as `amount` and "
        "records amount_paise=True in history. Unreachable via HTTP because ReplayInput enforces "
        "strict=True int."
    ),
)
def test_engine_direct_rejects_bool_amount():
    example, rows = _load_fixture()
    with pytest.raises((TypeError, ValueError, IncompleteLedger)):
        simulate(example, rows, True, _utc(5))  # type: ignore[arg-type]


@pytest.mark.xfail(
    strict=True,
    reason=(
        "DEFECT-2c api/replay/engine.py:124-169: simulate() accepts negative amount=-100 when "
        "T06 is held, recording amount_paise=-100 in history. Unreachable via HTTP because "
        "ReplayInput enforces ge=600000."
    ),
)
def test_engine_direct_rejects_negative_amount_when_held():
    example, rows = _load_fixture()
    with pytest.raises((ValueError, IncompleteLedger)):
        simulate(example, rows, -100, _utc(5))


@pytest.mark.xfail(
    strict=True,
    reason=(
        "DEFECT-3 api/replay/engine.py:146: simulate() raises TypeError on naive datetime `hold` "
        "instead of ValueError/IncompleteLedger. Unreachable via HTTP because ReplayInput enforces "
        "AwareDatetime."
    ),
)
def test_engine_direct_rejects_naive_hold_with_value_error():
    example, rows = _load_fixture()
    with pytest.raises((ValueError, IncompleteLedger)):
        simulate(example, rows, 600_000, datetime(2026, 1, 1, 9, 5))


@pytest.mark.xfail(
    strict=True,
    reason=(
        "DEFECT-4 api/replay/engine.py:38: Account.send() raises ZeroDivisionError when "
        "self.balance == 0 and amount == 0. Unreachable in dispute-v1."
    ),
)
def test_account_send_zero_balance_zero_amount_no_zero_division():
    sender, receiver = Account(0), Account(0)
    sender.send(receiver, 0)
    assert sender.balance == 0 and receiver.balance == 0


@pytest.mark.xfail(
    strict=True,
    reason=(
        "DEFECT-5 api/replay/engine.py:36-47: Account.send(self, self, amount) corrupts bounds "
        "(minimum drops from 50 to 0 on a 60 self-transfer of balance 100, disputed 50). "
        "Unreachable in dispute-v1 because check_example() forbids self-transfers."
    ),
)
def test_account_send_self_transfer_preserves_bounds():
    acct = Account(balance=100, disputed=Fraction(50), minimum=50, maximum=100)
    acct.send(acct, 60)
    assert acct.minimum == 50 and acct.maximum == 100


@pytest.mark.parametrize("bad_amount", [0, 1, 599_999, 900_001])
def test_engine_direct_unheld_underfunded_amounts_raise_incomplete_ledger(bad_amount: int):
    example, rows = _load_fixture()
    with pytest.raises(IncompleteLedger):
        simulate(example, rows, bad_amount, _utc(9))


def test_engine_direct_negative_amount_unheld_caught_by_conservation_check():
    example, rows = _load_fixture()
    with pytest.raises(ArithmeticError, match="conservation"):
        simulate(example, rows, -100, _utc(9))
