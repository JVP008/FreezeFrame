"""Integration tests for GET /api/v1/runs/{run_id}/cases/{case_id}/communities."""

import pytest
from fastapi.testclient import TestClient

from api.app.main import ROOT, app

RUNS = "/api/v1/runs"
TRANSFERS_CSV = (ROOT / "contracts/transfers.csv").read_text(encoding="utf8")


def at(minute: int) -> str:
    return f"2026-01-01T09:{minute:02}:00Z"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("FREEZEFRAME_DB", str(tmp_path / "communities_test.duckdb"))
    with TestClient(app) as session:
        yield session


def upload_csv(client: TestClient, data: str) -> str:
    resp = client.post(RUNS, files={"file": ("test.csv", data, "text/csv")})
    assert resp.status_code == 202, resp.text
    return resp.json()["run_id"]


def first_case_id(client: TestClient, run_id: str, as_of: str) -> str:
    resp = client.get(f"{RUNS}/{run_id}/cases", params={"as_of": as_of})
    assert resp.status_code == 200, resp.text
    cases = resp.json()["cases"]
    assert cases, f"Expected at least one case at {as_of}"
    return cases[0]["case_id"]


def test_communities_timeline_later_evidence_and_rewind(client):
    run_id = upload_csv(client, TRANSFERS_CSV)
    case_id = first_case_id(client, run_id, at(8))
    url = f"{RUNS}/{run_id}/cases/{case_id}/communities"

    # 09:04: case not yet visible -> 404.
    before = client.get(url, params={"as_of": at(4)})
    assert before.status_code == 404

    # 09:08: relay visible, no T07 return edge, deterministic Louvain + disclaimer.
    resp_08 = client.get(url, params={"as_of": at(8), "seed": 42})
    assert resp_08.status_code == 200, resp_08.text
    data_08 = resp_08.json()
    assert data_08["algorithm"] == "seeded_louvain"
    assert data_08["seed"] == 42
    assert isinstance(data_08["modularity"], (int, float))
    assert data_08["cutoff_as_of"] == at(8)
    assert "not a fraud probability" in data_08["disclaimer"].lower()
    assert "never summed" in data_08["disclaimer"].lower()

    members_08 = {m["account_id"]: m for m in data_08["members"]}
    assert set(members_08) == {"P1", "P2", "P3", "P4", "A", "B", "C"}
    assert "X" not in members_08
    assert members_08["A"]["role"] == "anchor"
    assert members_08["A"]["hop_distance"] == 0
    assert members_08["A"]["proximity_score"] == 1.0
    assert members_08["B"]["role"] == "anchor"
    assert members_08["B"]["hop_distance"] == 0
    assert members_08["B"]["proximity_score"] == 1.0
    assert members_08["C"]["hop_distance"] == 1
    assert members_08["C"]["proximity_score"] == 0.5
    assert members_08["P1"]["proximity_score"] is None

    trace_08 = data_08["trace"]
    assert trace_08["start_account"] == "A"
    assert trace_08["as_of"] == at(8)
    step_ids_08 = [s["transfer"]["transfer_id"] for s in trace_08["steps"]]
    assert step_ids_08 == ["T05", "T06"]
    assert all(not s["is_later_evidence"] for s in trace_08["steps"])
    assert "T07" not in step_ids_08
    assert data_08["truncation"]["truncated"] is False

    # 09:10: T07 loop-closing return edge appears as later evidence.
    resp_10 = client.get(url, params={"as_of": at(10), "seed": 42})
    assert resp_10.status_code == 200, resp_10.text
    data_10 = resp_10.json()
    assert data_10["cutoff_as_of"] == at(10)
    steps_by_id_10 = {s["transfer"]["transfer_id"]: s for s in data_10["trace"]["steps"]}
    assert "T05" in steps_by_id_10
    assert "T06" in steps_by_id_10
    assert "T07" in steps_by_id_10
    assert steps_by_id_10["T05"]["is_later_evidence"] is False
    assert steps_by_id_10["T06"]["is_later_evidence"] is False
    assert steps_by_id_10["T07"]["is_later_evidence"] is True
    assert steps_by_id_10["T07"]["visible_from"] == at(10)
    assert steps_by_id_10["T07"]["transfer"]["amount_paise"] == 100000
    assert steps_by_id_10["T07"]["transfer"]["currency"] == "INR"
    assert "X" not in {m["account_id"] for m in data_10["members"]}

    # 09:12: T08 -> X appears as later evidence and member X enters the graph.
    resp_12 = client.get(url, params={"as_of": at(12), "seed": 42})
    assert resp_12.status_code == 200, resp_12.text
    data_12 = resp_12.json()
    assert "X" in {m["account_id"] for m in data_12["members"]}
    steps_by_id_12 = {s["transfer"]["transfer_id"]: s for s in data_12["trace"]["steps"]}
    assert "T08" in steps_by_id_12
    assert steps_by_id_12["T08"]["is_later_evidence"] is True

    # Rewind to 09:08: T07, T08, and future node X disappear completely and output matches verbatim.
    rewind_08 = client.get(url, params={"as_of": at(8), "seed": 42})
    assert rewind_08.status_code == 200, rewind_08.text
    assert rewind_08.json() == data_08


def test_communities_deterministic_repeat_calls(client):
    run_id = upload_csv(client, TRANSFERS_CSV)
    case_id = first_case_id(client, run_id, at(12))
    url = f"{RUNS}/{run_id}/cases/{case_id}/communities"

    first = client.get(url, params={"as_of": at(12), "seed": 42})
    second = client.get(url, params={"as_of": at(12), "seed": 42})
    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json() == second.json()


def test_communities_error_and_validation_responses(client):
    run_id = upload_csv(client, TRANSFERS_CSV)
    case_id = first_case_id(client, run_id, at(8))

    # Unknown run -> 404.
    assert client.get(f"{RUNS}/run-does-not-exist/cases/{case_id}/communities").status_code == 404
    # Demo fixture -> 404 honest unavailable message.
    demo_resp = client.get(f"{RUNS}/demo/cases/case-01/communities")
    assert demo_resp.status_code == 404
    assert "demo" in demo_resp.json()["detail"].lower()
    # Unknown case -> 404.
    assert client.get(f"{RUNS}/{run_id}/cases/relay-missing/communities").status_code == 404
    # Naive / invalid as_of -> 422.
    assert (
        client.get(
            f"{RUNS}/{run_id}/cases/{case_id}/communities",
            params={"as_of": "2026-01-01T09:08:00"},
        ).status_code
        == 422
    )
    assert (
        client.get(
            f"{RUNS}/{run_id}/cases/{case_id}/communities",
            params={"as_of": "not-a-timestamp"},
        ).status_code
        == 422
    )
    # Out-of-bounds caps -> 422.
    assert (
        client.get(
            f"{RUNS}/{run_id}/cases/{case_id}/communities",
            params={"as_of": at(8), "max_hops": 7},
        ).status_code
        == 422
    )
    assert (
        client.get(
            f"{RUNS}/{run_id}/cases/{case_id}/communities",
            params={"as_of": at(8), "max_transfers": 201},
        ).status_code
        == 422
    )


def test_communities_truncation_metadata_on_dense_graph(client):
    lines = [
        "transfer_id,sender_id,receiver_id,occurred_at,amount_paise,currency,observed_at",
        "D01,S1,A,2026-01-01T09:00:00Z,100000,INR,2026-01-01T09:00:00Z",
        "D02,A,B,2026-01-01T09:02:00Z,80000,INR,2026-01-01T09:02:00Z",
        "D03,B,C,2026-01-01T09:04:00Z,60000,INR,2026-01-01T09:04:00Z",
    ]
    # Add 12 extra outgoing transfers from A so max_transfers=5 deterministically truncates.
    for i in range(1, 13):
        lines.append(
            f"E{i:02d},A,N{i:02d},2026-01-01T09:05:00Z,1000,INR,2026-01-01T09:05:00Z"
        )
    dense_csv = "\n".join(lines) + "\n"

    run_id = upload_csv(client, dense_csv)
    case_id = first_case_id(client, run_id, at(6))
    url = f"{RUNS}/{run_id}/cases/{case_id}/communities"

    resp_transfers = client.get(url, params={"as_of": at(6), "max_transfers": 5, "max_hops": 6})
    assert resp_transfers.status_code == 200, resp_transfers.text
    trunc = resp_transfers.json()["truncation"]
    assert trunc["truncated"] is True
    assert trunc["max_transfers"] == 5
    assert trunc["inspected_transfers"] <= 5
    assert trunc["truncation_reason"]
    assert "max_transfers_reached:5" in trunc["truncation_reason"]
    assert resp_transfers.json()["trace"]["truncation"] == trunc

    resp_hops = client.get(url, params={"as_of": at(6), "max_hops": 1, "max_transfers": 200})
    assert resp_hops.status_code == 200, resp_hops.text
    hop_trunc = resp_hops.json()["truncation"]
    assert hop_trunc["truncated"] is True
    assert hop_trunc["max_hops"] == 1
    assert "max_hops_reached:1" in hop_trunc["truncation_reason"]

def test_communities_disconnected_payment_does_not_change_case(client):
    def snapshot(data):
        run_id = upload_csv(client, data)
        case_id = first_case_id(client, run_id, at(8))
        resp = client.get(f"{RUNS}/{run_id}/cases/{case_id}/communities", params={"as_of": at(8)})
        assert resp.status_code == 200, resp.text
        return resp.json()

    unrelated = f"Z10,X1,X2,{at(2)},1000,INR,{at(2)}\n"
    baseline = snapshot(TRANSFERS_CSV)
    assert snapshot(TRANSFERS_CSV.rstrip() + "\n" + unrelated) == baseline


def test_communities_earlier_incoming_payment_cannot_be_a_return_hop(client):
    # B -> A then A -> B is ordered from B only. Rotating it to start at A
    # would send the trace backward in time from 09:03 to 09:02.
    earlier = f"Z11,B,A,{at(2)},100,INR,{at(2)}\n"
    run_id = upload_csv(client, TRANSFERS_CSV.rstrip() + "\n" + earlier)
    case_id = first_case_id(client, run_id, at(8))
    url = f"{RUNS}/{run_id}/cases/{case_id}/communities"
    for minute, expected in [(8, ["T05", "T06"]), (10, ["T05", "T06", "T07"])]:
        resp = client.get(url, params={"as_of": at(minute)})
        assert resp.status_code == 200, resp.text
        trace = resp.json()["trace"]
        assert trace["start_account"] == "A"
        assert [s["transfer"]["transfer_id"] for s in trace["steps"]] == expected


def test_communities_trace_closure_respects_hop_budget(client):
    run_id = upload_csv(client, TRANSFERS_CSV)
    case_id = first_case_id(client, run_id, at(10))
    url = f"{RUNS}/{run_id}/cases/{case_id}/communities"
    resp = client.get(url, params={"as_of": at(10), "max_hops": 2})
    assert resp.status_code == 200, resp.text
    trace = resp.json()["trace"]
    assert [s["transfer"]["transfer_id"] for s in trace["steps"]] == ["T05", "T06"]
    assert trace["truncation"]["truncated"]
    assert "max_hops_reached:2" in trace["truncation"]["truncation_reason"]
