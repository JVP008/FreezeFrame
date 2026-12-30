"""HTTP API tests proving get_detector() wires api.detection.graph_detector cleanly."""

import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.app.detector_adapter import get_detector, relay_rules
from api.app.main import ROOT, app
from api.detection import DETECTOR_VERSION, get_graph_detector
from api.shared.models import IngestionCounts, NormalizedTransfer

RUNS = "/api/v1/runs"
TRANSFERS_CSV = (ROOT / "contracts" / "transfers.csv").read_text(encoding="utf-8")


def _at(minute: int) -> str:
    return f"2026-01-01T09:{minute:02}:00Z"


def _utc(minute: int) -> datetime:
    return datetime(2026, 1, 1, 9, minute, 0, tzinfo=UTC)


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("FREEZEFRAME_DB", str(tmp_path / "graph_provider.duckdb"))
    with TestClient(app) as session:
        yield session


def _upload_csv(client: TestClient, data: str = TRANSFERS_CSV) -> str:
    res = client.post(RUNS, files={"file": ("transfers.csv", data, "text/csv")})
    assert res.status_code == 202, res.text
    return f"{RUNS}/{res.json()['run_id']}/cases"


def test_default_get_detector_returns_graph_provider_without_circular_import():
    resolved = get_detector()
    assert resolved is get_graph_detector()
    assert resolved is not relay_rules

    # Verify fresh-interpreter import order (detector_adapter first, then detection).
    check = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "from api.app.detector_adapter import get_detector, relay_rules; "
                "d = get_detector(); "
                "assert d is not relay_rules; "
                "from api.detection import get_graph_detector, DETECTOR_VERSION; "
                "assert d is get_graph_detector(); "
                "print(DETECTOR_VERSION)"
            ),
        ],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    assert check.stdout.strip() == DETECTOR_VERSION


def test_api_at02_timeline_rewind_and_report(client: TestClient):
    queue = _upload_csv(client)

    # 09:04: no relay alert yet.
    q04 = client.get(queue, params={"as_of": _at(4)})
    assert q04.status_code == 200
    assert q04.json()["model_version"] == DETECTOR_VERSION
    assert q04.json()["cases"] == []

    # 09:08: relay visible (A 90%, B 66.7%), T06 present, no loop yet.
    q08 = client.get(queue, params={"as_of": _at(8)}).json()
    assert q08["model_version"] == DETECTOR_VERSION
    assert q08["total"] == 1
    cid = q08["cases"][0]["case_id"]
    assert cid.startswith("relay-")
    d08 = client.get(f"{queue}/{cid}", params={"as_of": _at(8)}).json()
    assert d08["first_alert_at"] == _at(8)
    assert d08["anchor_accounts"] == ["A", "B"]
    assert d08["evidence_ids"] == ["T01", "T02", "T03", "T04", "T05", "T06"]
    assert d08["later_evidence_ids"] == []
    assert any("90%" in r and "T05" in r for r in d08["first_reasons"])
    assert any("66.7%" in r and "T06" in r for r in d08["first_reasons"])
    assert not any("loop" in r.lower() for r in d08["reasons"])
    assert client.get(f"{queue}/{cid}", params={"as_of": _at(4)}).status_code == 404

    # 09:10: same case_id, immutable first_reasons, T07 loop added in later_evidence.
    d10 = client.get(f"{queue}/{cid}", params={"as_of": _at(10)}).json()
    assert d10["first_alert_at"] == _at(8)
    assert d10["evidence_ids"] == d08["evidence_ids"]
    assert d10["first_reasons"] == d08["first_reasons"]
    assert d10["later_evidence_ids"] == ["T07"]
    assert d10["later_evidence_visible_from"] == {"T07": _at(10)}
    assert any("loop" in r.lower() and "T07" in r for r in d10["later_reasons"])

    # Review at 09:10 must NOT match a rewound 09:08 export (409).
    rev10 = client.post(
        f"{queue}/{cid}/reviews",
        json={
            "as_of": _at(10),
            "method": "rules",
            "decision": "Escalate for review",
            "reason": "Loop visible at 09:10.",
        },
    )
    assert rev10.status_code == 201
    rid10 = rev10.json()["review_id"]
    assert (
        client.get(
            f"{queue}/{cid}/report",
            params={"as_of": _at(10), "method": "rules", "review_id": rid10},
        ).status_code
        == 200
    )
    assert (
        client.get(
            f"{queue}/{cid}/report",
            params={"as_of": _at(8), "method": "rules", "review_id": rid10},
        ).status_code
        == 409
    )

    # Rewind to 09:08 removes T07 and matches original snapshot identically.
    rewound = client.get(f"{queue}/{cid}", params={"as_of": _at(8)}).json()
    assert rewound == d08
    rep08 = client.get(f"{queue}/{cid}/report", params={"as_of": _at(8), "method": "rules"})
    assert rep08.status_code == 200
    assert rep08.json()["model_version"] == DETECTOR_VERSION
    assert rep08.json()["case"] == d08
    assert "T07" not in rep08.text


def test_api_delayed_t06_cannot_backdate_evidence(client: TestClient):
    lines = TRANSFERS_CSV.splitlines()
    # Delay observation of T06 (row index 6) from 09:08 to 09:11.
    lines[6] = lines[6].rsplit(",", 1)[0] + "," + _at(11)
    queue = _upload_csv(client, "\n".join(lines))

    for minute in (4, 8, 10):
        res = client.get(queue, params={"as_of": _at(minute)}).json()
        assert res["cases"] == []

    q11 = client.get(queue, params={"as_of": _at(11)}).json()
    assert q11["total"] == 1
    assert q11["model_version"] == DETECTOR_VERSION
    cid = q11["cases"][0]["case_id"]
    d11 = client.get(f"{queue}/{cid}", params={"as_of": _at(11)}).json()
    assert d11["first_alert_at"] == _at(11)
    assert "T06" in d11["evidence_ids"]
    assert "T07" in d11["evidence_ids"]


def test_api_model_method_fallback_disclosed(client: TestClient):
    queue = _upload_csv(client)
    res = client.get(queue, params={"as_of": _at(8), "method": "model"})
    assert res.status_code == 200
    body = res.json()
    assert body["requested_method"] == "model"
    assert body["method"] == "rules"
    assert body["model_version"] == DETECTOR_VERSION
    assert any("unavailable" in w.lower() for w in body["warnings"])


def test_api_mixed_and_non_inr_currencies_emit_honest_warnings(client: TestClient):
    store = app.state.run_store
    mixed_rows = [
        NormalizedTransfer(
            transfer_id="FX1",
            sender_id="ibm:3:001:000ABC",
            receiver_id="ibm:1:1:000ABC",
            occurred_at=_utc(1),
            observed_at=_utc(1),
            paid_minor=10000,
            paid_currency="US Dollar",
            paid_currency_scale=2,
            received_minor=9200,
            received_currency="Euro",
            received_currency_scale=2,
            source_row_id="hi-small-row:2",
        ),
        NormalizedTransfer(
            transfer_id="INR_UNSCALED",
            sender_id="P1",
            receiver_id="A",
            occurred_at=_utc(2),
            observed_at=_utc(2),
            paid_minor=50000,
            paid_currency="INR",
            paid_currency_scale=None,
            received_minor=50000,
            received_currency="INR",
            received_currency_scale=None,
            paid_raw="500.00",
            received_raw="500.00",
            source_row_id="hi-small-row:3",
        ),
        NormalizedTransfer(
            transfer_id="INR_OUT1",
            sender_id="A",
            receiver_id="B",
            occurred_at=_utc(3),
            observed_at=_utc(3),
            paid_minor=45000,
            paid_currency="INR",
            paid_currency_scale=2,
            received_minor=45000,
            received_currency="INR",
            received_currency_scale=2,
            source_row_id="hi-small-row:4",
        ),
        NormalizedTransfer(
            transfer_id="INR_OUT2",
            sender_id="B",
            receiver_id="C",
            occurred_at=_utc(5),
            observed_at=_utc(5),
            paid_minor=30000,
            paid_currency="INR",
            paid_currency_scale=2,
            received_minor=30000,
            received_currency="INR",
            received_currency_scale=2,
            source_row_id="hi-small-row:5",
        ),
    ]
    counts = IngestionCounts(
        received_rows=len(mixed_rows),
        valid_rows=len(mixed_rows),
        duplicate_rows=0,
        rejected_rows=0,
        persisted_rows=len(mixed_rows),
        accepted_rows=len(mixed_rows),
    )
    store.create_run_with_transfers(
        run_id="mixed-ccy-test",
        source="ibm_amlworld",
        source_name="synthetic_mixed.csv",
        schema_version="ibm-adapter-v2",
        status="ready",
        file_sha256="a" * 64,
        transfers=mixed_rows,
        counts=counts,
        window_start=_utc(1),
        window_end=_utc(5),
        assumptions=["Synthetic test fixture."],
        warnings=[],
        errors=[],
        total_error_count=0,
        errors_truncated=False,
    )

    res = client.get(f"{RUNS}/mixed-ccy-test/cases", params={"as_of": _at(10)})
    assert res.status_code == 200
    body = res.json()
    assert body["model_version"] == DETECTOR_VERSION
    assert body["cases"] == []
    joined = " ".join(body["warnings"]).lower()
    assert "multiple currencies" in joined
    assert "unknown currency scale" in joined
    assert "incompatible currency" in joined
    assert "inr" in joined and "us dollar" in joined and "euro" in joined
