"""Integration acceptance checks for Pranay's AT-02/03/04 backend interfaces."""

import json
from fractions import Fraction

import pytest
from fastapi.testclient import TestClient

from api.app.main import ROOT, app

RUNS = "/api/v1/runs"
REPLAY = "/api/v1/replay"
DATA = (ROOT / "contracts/transfers.csv").read_text(encoding="utf8")


def at(minute):
    return f"2026-01-01T09:{minute:02}:00Z"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("FREEZEFRAME_DB", str(tmp_path / "case.duckdb"))
    with TestClient(app) as session:
        yield session


def upload(client, data=DATA):
    result = client.post(RUNS, files={"file": ("test.csv", data, "text/csv")})
    assert result.status_code == 202
    return f"{RUNS}/{result.json()['run_id']}/cases"


def get_case(client, queue, minute):
    params = {"as_of": at(minute)}
    result = client.get(queue, params=params)
    assert result.status_code == 200, result.text
    summary = result.json()["cases"][0]
    url = queue + "/" + summary["case_id"]
    snapshot = client.get(url, params=params)
    assert snapshot.status_code == 200
    return url, snapshot.json()


def test_relay_and_rewind(client):
    queue = upload(client)
    assert client.get(queue, params={"as_of": at(4)}).json()["cases"] == []
    url, first = get_case(client, queue, 8)
    assert first["method"] == "rules" and first["first_alert_at"] == at(8)
    assert first["evidence_ids"] == [f"T0{i}" for i in range(1, 7)]
    assert first["anchor_accounts"] == ["A", "B"]
    assert first["later_evidence_ids"] == []
    assert client.get(url, params={"as_of": at(4)}).status_code == 404
    later_url, later = get_case(client, queue, 10)
    assert later_url == url
    assert later["first_alert_at"] == first["first_alert_at"]
    assert later["evidence_ids"] == first["evidence_ids"]
    assert later["later_evidence_ids"] == ["T07"]
    assert any("loop" in reason.lower() for reason in later["reasons"])
    assert client.get(url, params={"as_of": at(8)}).json() == first
    assert client.get(queue, params={"as_of": "2026-01-01T09:08:00"}).status_code == 422


def test_no_hardcoded_accounts_and_late_receipt(client):
    lines = DATA.splitlines()[:7]
    lines[-1] = lines[-1].rsplit(",", 1)[0] + "," + at(11)
    csv = "\n".join(lines).replace(",A,", ",account-21,").replace("T06", "wire")
    queue = upload(client, csv)
    assert client.get(queue, params={"as_of": at(10)}).json()["cases"] == []
    _, case = get_case(client, queue, 11)
    assert case["first_alert_at"] == at(11)
    assert "account-21" in case["anchor_accounts"] and "wire" in case["evidence_ids"]


def test_merchant_and_time_ties(client):
    for lines in (DATA.splitlines()[:5], DATA.splitlines()[:7]):
        csv = "\n".join(lines).replace(at(8), at(3))
        assert client.get(upload(client, csv)).json()["cases"] == []


def test_review_export_and_isolation(client):
    queue = upload(client)
    url, snapshot = get_case(client, queue, 8)
    body = {
        "decision": "Needs context",
        "reason": "Check the merchant records.",
        "as_of": at(8),
        "method": "rules",
    }
    for bad in ({"reason": " "}, {"decision": "Freeze"}):
        assert client.post(url + "/reviews", json=body | bad).status_code == 422
    saved = client.post(url + "/reviews", json=body)
    assert saved.status_code == 201, saved.text
    params = {"review_id": saved.json()["review_id"], "as_of": at(8), "method": "rules"}
    response = client.get(url + "/report", params=params)
    assert response.status_code == 200 and "attachment" in response.headers["content-disposition"]
    assert response.json()["case"] == snapshot
    assert response.json()["review"]["reason"] == body["reason"]
    assert "T07" not in response.text
    assert client.get(url + "/report", params=params | {"as_of": at(10)}).status_code == 409
    assert (
        client.get(url + "/report", params=params | {"method": "sender_count"}).status_code == 409
    )
    other, _ = get_case(client, upload(client), 8)
    assert client.get(other + "/report", params=params).status_code == 409
    with TestClient(app) as restarted:
        assert restarted.get(url + "/report", params=params).json() == response.json()


def test_demo_report(client):
    url = RUNS + "/demo/cases/case-01"
    assert client.get(url + "/report").json()["case"] == client.get(url).json()


@pytest.mark.parametrize(
    "amount,remaining,low,high,disputed,legitimate,exit_c",
    [
        (600000, 300000, 100000, 300000, 250000, 50000, 0),
        (720000, 180000, 0, 180000, 150000, 30000, 120000),
        (900000, 0, 0, 0, 0, 0, 300000),
    ],
)
def test_replay(client, amount, remaining, low, high, disputed, legitimate, exit_c):
    response = client.post(REPLAY, json={"onward_amount_paise": amount})
    assert response.status_code == 200, response.text
    output = response.json()
    early, late = output["scenarios"]
    assert [e["transfer_id"] for e in early["skipped"]] == ["T06", "T07", "T08"]
    assert early["balances_paise"] == {"A": 300000, "B": 900000, "C": 0, "X": 0}
    assert early["disputed_paise"] == 750000
    assert early["legitimate_paise"] == 150000
    assert early["bounds_paise"] == [700000, 900000]
    assert late["balances_paise"] == {"A": 400000, "B": remaining, "C": exit_c, "X": 500000}
    assert late["bounds_paise"] == [low, high]
    assert late["disputed_paise"] == disputed and late["legitimate_paise"] == legitimate
    for scenario in [early, late]:
        assert sum(scenario["balances_paise"].values()) == 1200000
        assert not any(v < 0 for v in scenario["balances_paise"].values())
    assert output["disputed_difference_paise"] == 750000 - disputed
    assert (ROOT / "contracts/transfers.csv").read_text(encoding="utf8") == DATA


def test_inclusive_hold_and_invalid_edits(client):
    result = client.post(REPLAY, json={"hold_times": [at(8), at(9)], "onward_amount_paise": 600001})
    early, late = result.json()["scenarios"]
    assert early["skipped"][0]["transfer_id"] == "T06"
    assert late["disputed_paise"] + late["legitimate_paise"] == 299999
    assert late["disputed_paise"] == round(Fraction(299999 * 5, 6))
    for amount in [599999, 900001, 600000.5, "720000", True]:
        assert client.post(REPLAY, json={"onward_amount_paise": amount}).status_code == 422
    for holds in [[at(9), at(5)], [at(3), at(9)], [at(5), at(15)]]:
        assert client.post(REPLAY, json={"hold_times": holds}).status_code == 422
    assert client.post(REPLAY, json={}).json()["onward_amount_paise"] == 600000


@pytest.mark.parametrize("missing", ["opening_paise", "disputed_ids", "history"])
def test_missing_evidence_is_unavailable(client, tmp_path, monkeypatch, missing):
    from api.app.routes import replay

    manifest = json.loads((ROOT / "contracts/replay.json").read_text())
    if missing != "history":
        del manifest[missing]
    (tmp_path / "replay.json").write_text(json.dumps(manifest))
    ledger = DATA if missing != "history" else "\n".join(DATA.splitlines()[:-1])
    (tmp_path / "transfers.csv").write_text(ledger)
    monkeypatch.setattr(replay, "FIXTURES", tmp_path)
    result = client.post(REPLAY, json={}).json()
    assert result["available"] is False and result["reason"]
    assert result["scenarios"] == []


def test_detector_plugin_receives_only_visible_rows(client):
    from api.app.detector_adapter import Detection, Finding, get_detector

    queue = upload(client)
    seen = []

    def provider(rows, *, as_of, method):
        seen[:] = [r.transfer_id for r in rows]
        return Detection(
            "model",
            "test-model-v1",
            [Finding("chosen", as_of, ["A"], ["T05"], ["Selected by test provider"], 0.8)],
            [],
        )

    app.dependency_overrides[get_detector] = lambda: provider
    try:
        params = {"as_of": at(8), "method": "model"}
        res = client.get(queue + "/chosen", params=params)
        assert res.status_code == 200
        assert seen == [f"T0{i}" for i in range(1, 7)]
        assert res.json()["model_version"] == "test-model-v1"
        assert res.json()["evidence_ids"] == ["T05"]
        assert (
            client.get(queue + "/chosen", params={"as_of": at(0), "method": "model"}).status_code
            == 502
        )
    finally:
        del app.dependency_overrides[get_detector]


def test_fallback_disclosed_and_replay_is_separate(client):
    url, original = get_case(client, upload(client), 10)
    model = client.get(url, params={"as_of": at(10), "method": "model"}).json()
    assert model["method"] == "rules" and model["requested_method"] == "model"
    assert any("unavailable" in warning for warning in model["warnings"])
    assert client.post(REPLAY, json={"onward_amount_paise": 900000}).status_code == 200
    assert client.get(url, params={"as_of": at(10)}).json() == original
    assert client.get(url + "/report", params={"as_of": at(8)}).json()["review"] is None


def test_two_rings_sharing_a_payer_stay_separate(client):
    lines = DATA.splitlines()
    other = [
        row.replace("T0", "U0", 1).replace(",A,", ",D,").replace(",B,", ",E,").replace(",C,", ",F,")
        for row in lines[1:7]
    ]
    queue = upload(client, "\n".join(lines + other))
    results = client.get(queue, params={"limit": 1}).json()
    assert results["total"] == 2 and len(results["cases"]) == 1
    assert results["cases"][0]["anchor_accounts"] == ["A", "B"]
    assert client.get(queue, params={"limit": 0}).status_code == 422


def test_late_credit_does_not_erase_first_alert(client):
    extra = "late,P1,A,2026-01-01T09:01:00Z,2000000,INR," + at(11)
    queue = upload(client, DATA.strip() + "\n" + extra)
    url, original = get_case(client, queue, 8)
    after = client.get(url, params={"as_of": at(12)}).json()
    assert after["first_alert_at"] == original["first_alert_at"]
    assert after["evidence_ids"] == original["evidence_ids"]
    assert after["first_reasons"] == original["first_reasons"]


def test_future_loop_cannot_increase_earlier_score(client):
    queue = upload(client)
    url, first = get_case(client, queue, 8)
    prefix = "\n".join(DATA.splitlines()[:7])
    _, without_future = get_case(client, upload(client, prefix), 8)
    assert first["score"] == without_future["score"] == 1
    later = client.get(url, params={"as_of": at(10)}).json()
    assert later["first_alert_at"] == first["first_alert_at"]
    assert later["first_reasons"] == first["first_reasons"]
    assert later["score"] == 2


@pytest.mark.parametrize("bad_score", [float("nan"), float("inf"), float("-inf"), True])
def test_non_finite_or_bool_detector_score_rejected(client, bad_score):
    from api.app.detector_adapter import Detection, Finding, get_detector

    queue = upload(client)
    app.dependency_overrides[get_detector] = lambda: (
        lambda rows, *, as_of, method: Detection(
            "model", "m-v1", [Finding("c1", as_of, ["A"], ["T05"], ["r"], bad_score)], []
        )
    )
    try:
        assert client.get(queue, params={"as_of": at(8), "method": "model"}).status_code == 502
        assert (
            client.get(queue + "/c1", params={"as_of": at(8), "method": "model"}).status_code == 502
        )
    finally:
        del app.dependency_overrides[get_detector]


def test_duplicate_case_ids_and_offset_first_alert_normalization(client):
    from datetime import timedelta, timezone

    from api.app.detector_adapter import Detection, Finding, get_detector

    queue = upload(client)
    app.dependency_overrides[get_detector] = lambda: (
        lambda rows, *, as_of, method: Detection(
            "model",
            "m-v1",
            [
                Finding("dup", as_of, ["A"], ["T05"], ["r1"], 1.0),
                Finding("dup", as_of, ["B"], ["T06"], ["r2"], 0.5),
            ],
            [],
        )
    )
    try:
        assert client.get(queue, params={"as_of": at(8), "method": "model"}).status_code == 502
    finally:
        del app.dependency_overrides[get_detector]

    ist = timezone(timedelta(hours=5, minutes=30))
    app.dependency_overrides[get_detector] = lambda: (
        lambda rows, *, as_of, method: Detection(
            "model",
            "m-v1",
            [Finding("utc-check", as_of.astimezone(ist), ["A"], ["T05"], ["r"], 0.5)],
            [],
        )
    )
    try:
        res = client.get(queue + "/utc-check", params={"as_of": at(8), "method": "model"})
        assert res.status_code == 200
        assert res.json()["first_alert_at"] == at(8)
    finally:
        del app.dependency_overrides[get_detector]


def test_self_transfer_excluded_and_later_evidence_ordered_by_occurred_at(client):
    lines = DATA.splitlines()
    # Delay observation of T07 (09:10Z) until 09:13Z, after T08 (09:12Z) is observed.
    lines[7] = lines[7].rsplit(",", 1)[0] + "," + at(13)
    csv = "\n".join(lines) + "\nT99,C,C,2026-01-01T09:09:00Z,50000,INR,2026-01-01T09:09:00Z"
    queue = upload(client, csv)
    _, detail = get_case(client, queue, 13)
    assert "T99" not in detail["later_evidence_ids"]
    assert detail["later_evidence_ids"] == ["T07", "T08"]
    assert "loop" in detail["later_reasons"][0].lower()


def test_per_hop_window_includes_credit_13min_before_first_hop(client):
    hdr = DATA.splitlines()[0]
    csv = "\n".join(
        [
            hdr,
            "T00,P0,A,2026-01-01T08:50:00Z,1000000,INR,2026-01-01T08:50:00Z",
            "T05,A,B,2026-01-01T09:03:00Z,900000,INR,2026-01-01T09:03:00Z",
            "T06,B,C,2026-01-01T09:08:00Z,600000,INR,2026-01-01T09:08:00Z",
        ]
    )
    queue = upload(client, csv)
    _, detail = get_case(client, queue, 8)
    assert detail["first_alert_at"] == at(8)
    assert detail["evidence_ids"] == ["T00", "T05", "T06"]


def test_late_credit_qualifies_only_when_observed(client):
    hdr = DATA.splitlines()[0]
    csv = "\n".join(
        [
            hdr,
            "T1,P1,A,2026-01-01T09:00:00Z,250000,INR,2026-01-01T09:00:00Z",
            "T2,P2,A,2026-01-01T09:00:00Z,250000,INR,2026-01-01T09:00:00Z",
            "T3,P3,A,2026-01-01T09:01:00Z,250000,INR,2026-01-01T09:11:00Z",
            "T4,P4,A,2026-01-01T09:01:00Z,250000,INR,2026-01-01T09:11:00Z",
            "T5,A,B,2026-01-01T09:03:00Z,900000,INR,2026-01-01T09:03:00Z",
            "T6,B,C,2026-01-01T09:08:00Z,600000,INR,2026-01-01T09:08:00Z",
            "T7,C,A,2026-01-01T09:10:00Z,100000,INR,2026-01-01T09:10:00Z",
        ]
    )
    queue = upload(client, csv)
    assert client.get(queue, params={"as_of": at(8)}).json()["cases"] == []
    assert client.get(queue, params={"as_of": at(10)}).json()["cases"] == []
    _, detail = get_case(client, queue, 11)
    assert detail["first_alert_at"] == at(11)
    assert detail["later_evidence_ids"] == []


@pytest.mark.parametrize("amount", [600001, 600002, 600003, 600009, 899999])
def test_replay_paise_boundary_rounding_and_conservation(client, amount):
    res = client.post(REPLAY, json={"onward_amount_paise": amount})
    assert res.status_code == 200
    late = res.json()["scenarios"][1]
    remaining = 900000 - amount
    expected_disputed = round(Fraction(remaining * 5, 6))
    assert late["balances_paise"]["B"] == remaining
    assert late["disputed_paise"] == expected_disputed
    assert late["legitimate_paise"] == remaining - expected_disputed
    assert late["bounds_paise"][0] <= late["disputed_paise"] <= late["bounds_paise"][1]
    assert sum(late["balances_paise"].values()) == 1200000


def test_replay_offset_holds_and_extra_fields(client):
    res = client.post(
        REPLAY,
        json={"hold_times": ["2026-01-01T14:35:00+05:30", "2026-01-01T14:39:00+05:30"]},
    )
    assert res.status_code == 200
    assert res.json()["disputed_difference_paise"] == 500000
    assert res.json()["legitimate_difference_paise"] == 100000
    assert (
        client.post(REPLAY, json={"hold_times": [at(5), at(5)]}).status_code == 422
    )
    assert (
        client.post(REPLAY, json={"hold_times": ["2026-01-01T09:05:00", at(9)]}).status_code == 422
    )
    assert client.post(REPLAY, json={"extra": 1}).status_code == 422


def test_demo_review_restart_model_mismatch_and_reserved_hint(client):
    demo_url = RUNS + "/demo/cases/case-01"
    saved = client.post(
        demo_url + "/reviews",
        json={
            "as_of": "2026-01-01T14:38:00+05:30",
            "method": "sample_rules",
            "decision": "Dismiss",
            "reason": "Verified merchant payout.",
        },
    )
    assert saved.status_code == 201
    rid = saved.json()["review_id"]
    assert client.get(demo_url + "/report", params={"review_id": ""}).status_code == 409
    with TestClient(app) as restarted:
        assert restarted.get(demo_url + "/report", params={"review_id": rid}).status_code == 200
    reserved = client.get(RUNS + "/DEMO/cases")
    assert reserved.status_code == 404
    assert "/api/v1/runs/demo/cases/case-01" in reserved.json()["detail"]

    queue = upload(client)
    url, _ = get_case(client, queue, 8)
    model_rev = client.post(
        url + "/reviews",
        json={
            "as_of": at(8),
            "method": "model",
            "decision": "Needs context",
            "reason": "Checked fallback warning.",
        },
    )
    assert model_rev.status_code == 201
    mrid = model_rev.json()["review_id"]
    assert (
        client.get(
            url + "/report", params={"as_of": at(8), "method": "rules", "review_id": mrid}
        ).status_code
        == 409
    )
    assert (
        client.get(
            url + "/report", params={"as_of": at(8), "method": "model", "review_id": mrid}
        ).status_code
        == 200
    )


def test_review_storage_error_is_sanitized(client):
    from api.app.routes.dependencies import get_run_store
    from api.shared.errors import StorageError

    queue = upload(client)
    url, _ = get_case(client, queue, 8)
    real_store = app.state.run_store

    class FailingReviewStore:
        def get_run(self, run_id):
            return real_store.get_run(run_id)

        def get_transfers(self, run_id, *, as_of=None):
            return real_store.get_transfers(run_id, as_of=as_of)

        def save_review(self, entry, snapshot):
            raise StorageError("secret-db-path C:/internal/secret.duckdb")

        def matching_review(self, review_id, snapshot):
            raise StorageError("secret-db-path C:/internal/secret.duckdb")

    app.dependency_overrides[get_run_store] = lambda: FailingReviewStore()
    try:
        save_res = client.post(
            url + "/reviews",
            json={
                "as_of": at(8),
                "method": "rules",
                "decision": "Needs context",
                "reason": "Check error sanitization.",
            },
        )
        assert save_res.status_code == 500
        assert "secret" not in save_res.text.lower()
        rep_res = client.get(url + "/report", params={"as_of": at(8), "review_id": "abc"})
        assert rep_res.status_code == 500
        assert "secret" not in rep_res.text.lower()
    finally:
        app.dependency_overrides[get_run_store] = lambda: app.state.run_store


def _make_csv(*rows):
    hdr = DATA.splitlines()[0]
    return "\n".join([hdr, *rows])


def test_cross_hour_grouping_preserves_case_id_and_appends_evidence(client):
    t1 = "T01,P1,A,2026-01-01T09:50:00Z,1000000,INR,2026-01-01T09:50:00Z"
    t5 = "T05,A,B,2026-01-01T09:55:00Z,900000,INR,2026-01-01T09:55:00Z"
    t6a = "T06A,B,C1,2026-01-01T09:58:00Z,600000,INR,2026-01-01T09:58:00Z"
    t6b = "T06B,B,C2,2026-01-01T10:02:00Z,500000,INR,2026-01-01T10:02:00Z"
    queue = upload(client, _make_csv(t1, t5, t6a, t6b))

    early_list = client.get(queue, params={"as_of": "2026-01-01T09:58:00Z"}).json()
    assert early_list["total"] == 1
    case_id = early_list["cases"][0]["case_id"]
    early_detail = client.get(
        f"{queue}/{case_id}", params={"as_of": "2026-01-01T09:58:00Z"}
    ).json()

    later_list = client.get(queue, params={"as_of": "2026-01-01T10:02:00Z"}).json()
    assert later_list["total"] == 1
    assert later_list["cases"][0]["case_id"] == case_id
    later_detail = client.get(
        f"{queue}/{case_id}", params={"as_of": "2026-01-01T10:02:00Z"}
    ).json()
    assert later_detail["first_alert_at"] == "2026-01-01T09:58:00Z"
    assert later_detail["evidence_ids"] == ["T01", "T05", "T06A"]
    assert later_detail["later_evidence_ids"] == ["T06B"]
    assert later_detail["first_reasons"] == early_detail["first_reasons"]
    assert any("T06B" in r for r in later_detail["later_reasons"])
    assert len(later_detail["reasons"]) == len(set(later_detail["reasons"]))

    # Rewind must drop T06B evidence and reasons identically.
    rewound = client.get(f"{queue}/{case_id}", params={"as_of": "2026-01-01T09:58:00Z"}).json()
    assert rewound == early_detail


def test_same_hour_related_alert_accumulates_evidence_without_duplicates(client):
    t1 = "T01,P1,A,2026-01-01T09:50:00Z,1000000,INR,2026-01-01T09:50:00Z"
    t5 = "T05,A,B,2026-01-01T09:55:00Z,900000,INR,2026-01-01T09:55:00Z"
    t6a = "T06A,B,C1,2026-01-01T09:58:00Z,600000,INR,2026-01-01T09:58:00Z"
    t6b = "T06B,B,C2,2026-01-01T09:59:00Z,500000,INR,2026-01-01T09:59:00Z"
    queue = upload(client, _make_csv(t1, t5, t6a, t6b))

    early_list = client.get(queue, params={"as_of": "2026-01-01T09:58:00Z"}).json()
    assert early_list["total"] == 1
    case_id = early_list["cases"][0]["case_id"]
    early_detail = client.get(
        f"{queue}/{case_id}", params={"as_of": "2026-01-01T09:58:00Z"}
    ).json()

    later_list = client.get(queue, params={"as_of": "2026-01-01T09:59:00Z"}).json()
    assert later_list["total"] == 1
    assert later_list["cases"][0]["case_id"] == case_id
    later_detail = client.get(
        f"{queue}/{case_id}", params={"as_of": "2026-01-01T09:59:00Z"}
    ).json()
    assert later_detail["first_alert_at"] == "2026-01-01T09:58:00Z"
    assert later_detail["evidence_ids"] == ["T01", "T05", "T06A"]
    assert later_detail["later_evidence_ids"] == ["T06B"]
    assert any("T06B" in r for r in later_detail["later_reasons"])
    all_ids = later_detail["evidence_ids"] + later_detail["later_evidence_ids"]
    assert len(all_ids) == len(set(all_ids))
    assert len(later_detail["reasons"]) == len(set(later_detail["reasons"]))

    rewound = client.get(f"{queue}/{case_id}", params={"as_of": "2026-01-01T09:58:00Z"}).json()
    assert rewound == early_detail


def test_exact_60_minute_boundary_anchored_to_first_alert(client):
    t1 = "T01,P1,A,2026-01-01T08:50:00Z,1000000,INR,2026-01-01T08:50:00Z"
    t5 = "T05,A,B,2026-01-01T08:55:00Z,900000,INR,2026-01-01T08:55:00Z"
    t6a = "T06A,B,C1,2026-01-01T09:00:00Z,600000,INR,2026-01-01T09:00:00Z"
    t6_mid = "T06M,B,CM,2026-01-01T09:01:00Z,550000,INR,2026-01-01T09:45:00Z"
    t6_exact = "T06E,B,CE,2026-01-01T09:01:30Z,500000,INR,2026-01-01T10:00:00Z"
    t6_over = "T06O,B,CO,2026-01-01T09:02:00Z,480000,INR,2026-01-01T10:00:01Z"
    queue = upload(client, _make_csv(t1, t5, t6a, t6_mid, t6_exact, t6_over))

    at_exact = client.get(queue, params={"as_of": "2026-01-01T10:00:00Z"}).json()
    assert at_exact["total"] == 1
    case_id = at_exact["cases"][0]["case_id"]
    detail_exact = client.get(
        f"{queue}/{case_id}", params={"as_of": "2026-01-01T10:00:00Z"}
    ).json()
    assert detail_exact["first_alert_at"] == "2026-01-01T09:00:00Z"
    assert detail_exact["evidence_ids"] == ["T01", "T05", "T06A"]
    assert detail_exact["later_evidence_ids"] == ["T06M", "T06E"]

    # At +1s past 60m from first_alert_at (even though only 15m01s past T06M), open a new case.
    at_over = client.get(queue, params={"as_of": "2026-01-01T10:00:01Z"}).json()
    assert at_over["total"] == 2
    by_alert = {c["first_alert_at"]: c for c in at_over["cases"]}
    assert set(by_alert.keys()) == {"2026-01-01T09:00:00Z", "2026-01-01T10:00:01Z"}
    assert by_alert["2026-01-01T09:00:00Z"]["case_id"] == case_id
    detail_over = client.get(
        f"{queue}/{by_alert['2026-01-01T10:00:01Z']['case_id']}",
        params={"as_of": "2026-01-01T10:00:01Z"},
    ).json()
    assert "T06O" in detail_over["evidence_ids"]


def test_late_observed_related_trail_joins_original_case(client):
    t1 = "T01,P1,A,2026-01-01T09:50:00Z,1000000,INR,2026-01-01T09:50:00Z"
    t5 = "T05,A,B,2026-01-01T09:55:00Z,900000,INR,2026-01-01T09:55:00Z"
    t6a = "T06A,B,C1,2026-01-01T09:58:00Z,600000,INR,2026-01-01T09:58:00Z"
    t6b_late = "T06B,B,C2,2026-01-01T10:02:00Z,500000,INR,2026-01-01T10:15:00Z"
    queue = upload(client, _make_csv(t1, t5, t6a, t6b_late))

    before_obs = client.get(queue, params={"as_of": "2026-01-01T10:02:00Z"}).json()
    assert before_obs["total"] == 1
    case_id = before_obs["cases"][0]["case_id"]
    detail_before = client.get(
        f"{queue}/{case_id}", params={"as_of": "2026-01-01T10:02:00Z"}
    ).json()
    assert detail_before["later_evidence_ids"] == []

    after_obs = client.get(queue, params={"as_of": "2026-01-01T10:15:00Z"}).json()
    assert after_obs["total"] == 1
    assert after_obs["cases"][0]["case_id"] == case_id
    detail_after = client.get(
        f"{queue}/{case_id}", params={"as_of": "2026-01-01T10:15:00Z"}
    ).json()
    assert detail_after["first_alert_at"] == "2026-01-01T09:58:00Z"
    assert detail_after["later_evidence_ids"] == ["T06B"]


def test_unrelated_cases_stay_separate_and_input_order_is_deterministic(client):
    r1 = [
        "A1,P1,A,2026-01-01T09:50:00Z,1000000,INR,2026-01-01T09:50:00Z",
        "A5,A,B,2026-01-01T09:55:00Z,900000,INR,2026-01-01T09:55:00Z",
        "A6A,B,C1,2026-01-01T09:58:00Z,600000,INR,2026-01-01T09:58:00Z",
        "A6B,B,C2,2026-01-01T10:02:00Z,500000,INR,2026-01-01T10:02:00Z",
        "B1,P2,D,2026-01-01T09:51:00Z,1000000,INR,2026-01-01T09:51:00Z",
        "B5,D,E,2026-01-01T09:56:00Z,900000,INR,2026-01-01T09:56:00Z",
        "B6,E,F,2026-01-01T09:59:00Z,600000,INR,2026-01-01T09:59:00Z",
    ]
    q_fwd = upload(client, _make_csv(*r1))
    q_rev = upload(client, _make_csv(*reversed(r1)))
    params = {"as_of": "2026-01-01T10:02:00Z"}
    fwd = client.get(q_fwd, params=params).json()
    rev = client.get(q_rev, params=params).json()
    assert fwd["total"] == rev["total"] == 2
    assert fwd["cases"] == rev["cases"]
    fwd_details = [
        client.get(f"{q_fwd}/{c['case_id']}", params=params).json() for c in fwd["cases"]
    ]
    rev_details = [
        client.get(f"{q_rev}/{c['case_id']}", params=params).json() for c in rev["cases"]
    ]
    for fd, rd in zip(fwd_details, rev_details, strict=True):
        assert fd["case_id"] == rd["case_id"]
        assert fd["evidence_ids"] == rd["evidence_ids"]
        assert fd["later_evidence_ids"] == rd["later_evidence_ids"]
        assert fd["reasons"] == rd["reasons"]
        assert fd["score"] == rd["score"]


def test_same_timestamp_related_trails_group_without_duplicates(client):
    t1 = "T01,P1,A,2026-01-01T09:50:00Z,1000000,INR,2026-01-01T09:50:00Z"
    t5 = "T05,A,B,2026-01-01T09:55:00Z,900000,INR,2026-01-01T09:55:00Z"
    t6a = "T06A,B,C1,2026-01-01T09:58:00Z,600000,INR,2026-01-01T09:58:00Z"
    t6b = "T06B,B,C2,2026-01-01T09:58:00Z,500000,INR,2026-01-01T09:58:00Z"
    queue = upload(client, _make_csv(t1, t5, t6a, t6b))

    listing = client.get(queue, params={"as_of": "2026-01-01T09:58:00Z"}).json()
    assert listing["total"] == 1
    detail = client.get(
        f"{queue}/{listing['cases'][0]['case_id']}",
        params={"as_of": "2026-01-01T09:58:00Z"},
    ).json()
    assert detail["later_evidence_ids"] == []
    assert set(detail["evidence_ids"]) == {"T01", "T05", "T06A", "T06B"}
    assert len(detail["evidence_ids"]) == len(set(detail["evidence_ids"]))
    assert len(detail["reasons"]) == len(set(detail["reasons"]))
    assert any("T06B" in r for r in detail["first_reasons"])


def test_bug1_unstable_case_identity_preserves_earliest_alert(client):
    csv = _make_csv(
        "T1,P,A,2026-01-01T09:01:00Z,5000,INR,2026-01-01T09:01:00Z",
        "T2,D,B,2026-01-01T09:02:00Z,5000,INR,2026-01-01T09:02:00Z",
        "T3,A,B,2026-01-01T09:03:00Z,5000,INR,2026-01-01T09:03:00Z",
        "T4,B,C,2026-01-01T09:05:00Z,7000,INR,2026-01-01T09:05:00Z",
        "T5,Q,D,2026-01-01T09:00:00Z,5000,INR,2026-01-01T09:12:00Z",
    )
    queue = upload(client, csv)

    early_list = client.get(queue, params={"as_of": at(10)}).json()
    assert early_list["total"] == 1
    case_id = early_list["cases"][0]["case_id"]
    early_detail = client.get(f"{queue}/{case_id}", params={"as_of": at(10)}).json()
    assert early_detail["first_alert_at"] == at(5)
    assert early_detail["evidence_ids"] == ["T1", "T2", "T3", "T4"]

    rev_early = client.post(
        f"{queue}/{case_id}/reviews",
        json={
            "as_of": at(10),
            "method": "rules",
            "decision": "Needs context",
            "reason": "Early 09:10 review.",
        },
    )
    assert rev_early.status_code == 201
    rev_early_id = rev_early.json()["review_id"]

    later_list = client.get(queue, params={"as_of": at(12)}).json()
    assert later_list["total"] == 1
    assert later_list["cases"][0]["case_id"] == case_id

    later_res = client.get(f"{queue}/{case_id}", params={"as_of": at(12)})
    assert later_res.status_code == 200
    later_detail = later_res.json()
    assert later_detail["first_alert_at"] == at(5)
    assert later_detail["evidence_ids"] == ["T1", "T2", "T3", "T4"]
    assert later_detail["later_evidence_ids"] == ["T5"]
    assert later_detail["later_evidence_visible_from"] == {"T5": at(12)}
    assert later_detail["first_reasons"] == early_detail["first_reasons"]
    assert any("T2" in r for r in later_detail["later_reasons"])

    rewound = client.get(f"{queue}/{case_id}", params={"as_of": at(10)}).json()
    assert rewound == early_detail

    assert (
        client.get(
            f"{queue}/{case_id}/report",
            params={"as_of": at(10), "method": "rules", "review_id": rev_early_id},
        ).status_code
        == 200
    )
    assert (
        client.get(
            f"{queue}/{case_id}/report",
            params={"as_of": at(12), "method": "rules", "review_id": rev_early_id},
        ).status_code
        == 409
    )

    rev_later = client.post(
        f"{queue}/{case_id}/reviews",
        json={
            "as_of": at(12),
            "method": "rules",
            "decision": "Escalate for review",
            "reason": "Later 09:12 review.",
        },
    )
    assert rev_later.status_code == 201
    rev_later_id = rev_later.json()["review_id"]
    assert (
        client.get(
            f"{queue}/{case_id}/report",
            params={"as_of": at(12), "method": "rules", "review_id": rev_later_id},
        ).status_code
        == 200
    )
    assert (
        client.get(
            f"{queue}/{case_id}/report",
            params={"as_of": at(10), "method": "rules", "review_id": rev_later_id},
        ).status_code
        == 409
    )


def test_bug2_historical_evidence_immutable_with_late_relevance(client):
    csv = _make_csv(
        "T1,P,A,2026-01-01T09:01:00Z,10000,INR,2026-01-01T09:01:00Z",
        "T2,A,B,2026-01-01T09:02:00Z,10000,INR,2026-01-01T09:02:00Z",
        "T3,B,C,2026-01-01T09:05:00Z,5000,INR,2026-01-01T09:10:00Z",
        "T4,Q,B,2026-01-01T09:06:00Z,1000,INR,2026-01-01T09:06:00Z",
        "T5,B,D,2026-01-01T09:12:00Z,5500,INR,2026-01-01T09:12:00Z",
    )
    queue = upload(client, csv)

    early_list = client.get(queue, params={"as_of": at(10)}).json()
    assert early_list["total"] == 1
    case_id = early_list["cases"][0]["case_id"]
    early_detail = client.get(f"{queue}/{case_id}", params={"as_of": at(10)}).json()
    assert early_detail["first_alert_at"] == at(10)
    assert early_detail["evidence_ids"] == ["T1", "T2", "T3"]
    assert early_detail["later_evidence_ids"] == []

    rev_early = client.post(
        f"{queue}/{case_id}/reviews",
        json={
            "as_of": at(10),
            "method": "rules",
            "decision": "Needs context",
            "reason": "Initial 09:10 evidence review.",
        },
    )
    assert rev_early.status_code == 201
    rev_early_id = rev_early.json()["review_id"]

    later_list = client.get(queue, params={"as_of": at(12)}).json()
    assert later_list["total"] == 1
    assert later_list["cases"][0]["case_id"] == case_id
    later_detail = client.get(f"{queue}/{case_id}", params={"as_of": at(12)}).json()
    assert later_detail["first_alert_at"] == at(10)
    assert later_detail["evidence_ids"] == ["T1", "T2", "T3"]
    assert later_detail["later_evidence_ids"] == ["T4", "T5"]
    assert later_detail["later_evidence_visible_from"] == {"T4": at(12), "T5": at(12)}
    assert later_detail["first_reasons"] == early_detail["first_reasons"]
    assert any("T5" in r for r in later_detail["later_reasons"])

    rewound = client.get(f"{queue}/{case_id}", params={"as_of": at(10)}).json()
    assert rewound == early_detail

    rep_early = client.get(
        f"{queue}/{case_id}/report",
        params={"as_of": at(10), "method": "rules", "review_id": rev_early_id},
    )
    assert rep_early.status_code == 200
    assert "T4" not in rep_early.text and "T5" not in rep_early.text
    assert (
        client.get(
            f"{queue}/{case_id}/report",
            params={"as_of": at(12), "method": "rules", "review_id": rev_early_id},
        ).status_code
        == 409
    )

    rev_later = client.post(
        f"{queue}/{case_id}/reviews",
        json={
            "as_of": at(12),
            "method": "rules",
            "decision": "Escalate for review",
            "reason": "Updated 09:12 evidence review.",
        },
    )
    assert rev_later.status_code == 201
    rev_later_id = rev_later.json()["review_id"]
    rep_later = client.get(
        f"{queue}/{case_id}/report",
        params={"as_of": at(12), "method": "rules", "review_id": rev_later_id},
    )
    assert rep_later.status_code == 200
    assert rep_later.json()["case"]["evidence_ids"] == ["T1", "T2", "T3"]
    assert rep_later.json()["case"]["later_evidence_ids"] == ["T4", "T5"]
    assert (
        client.get(
            f"{queue}/{case_id}/report",
            params={"as_of": at(10), "method": "rules", "review_id": rev_later_id},
        ).status_code
        == 409
    )


@pytest.mark.parametrize(
    "bad_visible_from",
    [
        {"UNKNOWN": "2026-01-01T09:10:00Z"},
        {"T07": "2026-01-01T09:10:00"},
        {"T07": "2026-01-01T09:08:00Z"},
        {"T07": "2026-01-01T09:15:00Z"},
        {"T07": "2026-01-01T09:09:00Z"},
    ],
)
def test_invalid_later_evidence_visible_from_rejected(client, bad_visible_from):
    from datetime import datetime

    from api.app.detector_adapter import Detection, Finding, get_detector

    queue = upload(client)
    parsed = {k: datetime.fromisoformat(v) for k, v in bad_visible_from.items()}
    app.dependency_overrides[get_detector] = lambda: (
        lambda rows, *, as_of, method: Detection(
            "model",
            "m-v1",
            [
                Finding(
                    "c1",
                    datetime.fromisoformat(at(8)),
                    ["A"],
                    ["T05"],
                    ["initial"],
                    1.0,
                    later_evidence_ids=["T07"],
                    later_reasons=["later"],
                    later_evidence_visible_from=parsed,
                )
            ],
            [],
        )
    )
    try:
        assert client.get(queue + "/c1", params={"as_of": at(10), "method": "model"}).status_code == 502
    finally:
        del app.dependency_overrides[get_detector]


@pytest.mark.parametrize(
    "malformed_visible_from",
    [
        None,
        {"T07": "2026-01-01T09:10:00Z"},
        {"T07": None},
        ["T07"],
    ],
)
def test_malformed_later_evidence_visible_from_returns_502(client, malformed_visible_from):
    from datetime import datetime

    from api.app.detector_adapter import Detection, Finding, get_detector

    queue = upload(client)
    app.dependency_overrides[get_detector] = lambda: (
        lambda rows, *, as_of, method: Detection(
            "model",
            "m-v1",
            [
                Finding(
                    "c1",
                    datetime.fromisoformat(at(8)),
                    ["A"],
                    ["T05"],
                    ["initial"],
                    1.0,
                    later_evidence_ids=["T07"],
                    later_reasons=["later"],
                    later_evidence_visible_from=malformed_visible_from,
                )
            ],
            [],
        )
    )
    try:
        res = client.get(queue + "/c1", params={"as_of": at(10), "method": "model"})
        assert res.status_code == 502
    finally:
        del app.dependency_overrides[get_detector]


def test_omitted_later_evidence_visible_from_remains_supported(client):
    from datetime import datetime

    from api.app.detector_adapter import Detection, Finding, get_detector

    queue = upload(client)
    app.dependency_overrides[get_detector] = lambda: (
        lambda rows, *, as_of, method: Detection(
            "model",
            "m-v1",
            [
                Finding(
                    "c1",
                    datetime.fromisoformat(at(8)),
                    ["A"],
                    ["T05"],
                    ["initial"],
                    1.0,
                    later_evidence_ids=["T07"],
                    later_reasons=["later"],
                )
            ],
            [],
        )
    )
    try:
        res = client.get(queue + "/c1", params={"as_of": at(10), "method": "model"})
        assert res.status_code == 200
        assert res.json()["later_evidence_visible_from"] == {"T07": at(10)}
    finally:
        del app.dependency_overrides[get_detector]


def test_legacy_review_snapshot_compatibility_and_integrity(client):
    from datetime import datetime

    from api.app.detector_adapter import Detection, Finding, get_detector

    queue = upload(client)
    url8, snap8 = get_case(client, queue, 8)
    url10, snap10 = get_case(client, queue, 10)
    assert url8 == url10

    store = app.state.run_store

    def save_legacy(review_id: str, snapshot: dict) -> None:
        legacy = {k: v for k, v in snapshot.items() if k != "later_evidence_visible_from"}
        store.save_review(
            {
                "review_id": review_id,
                "decision": "Needs context",
                "reason": "Legacy review.",
                "recorded_at": "2026-01-01T09:15:00+00:00",
            },
            legacy,
        )

    # 1. Legacy empty later_evidence_ids matches unambiguously.
    save_legacy("legacy-empty", snap8)
    rep8 = client.get(
        url8 + "/report",
        params={"as_of": at(8), "method": "rules", "review_id": "legacy-empty"},
    )
    assert rep8.status_code == 200
    assert rep8.json()["review"]["review_id"] == "legacy-empty"
    assert rep8.json()["case"]["later_evidence_visible_from"] == {}

    # 2. Legacy non-empty later_evidence_ids matches when every visible_from == transfer.available_at > first_alert_at.
    save_legacy("legacy-t07", snap10)
    rep10 = client.get(
        url10 + "/report",
        params={"as_of": at(10), "method": "rules", "review_id": "legacy-t07"},
    )
    assert rep10.status_code == 200
    assert rep10.json()["review"]["review_id"] == "legacy-t07"
    assert rep10.json()["case"]["later_evidence_visible_from"] == {"T07": at(10)}

    # 3. Altered evidence on legacy snapshot MUST still return 409.
    tampered = {**snap10, "score": snap10["score"] + 1}
    save_legacy("legacy-tampered", tampered)
    assert (
        client.get(
            url10 + "/report",
            params={"as_of": at(10), "method": "rules", "review_id": "legacy-tampered"},
        ).status_code
        == 409
    )
    assert (
        client.get(
            url10 + "/report",
            params={"as_of": at(8), "method": "rules", "review_id": "legacy-t07"},
        ).status_code
        == 409
    )

    # 4. Ambiguous relevance timestamp (visible_from != available_at) MUST return 409.
    app.dependency_overrides[get_detector] = lambda: (
        lambda rows, *, as_of, method: Detection(
            "model",
            "m-v1",
            [
                Finding(
                    "c1",
                    datetime.fromisoformat(at(8)),
                    ["A"],
                    ["T05"],
                    ["initial"],
                    1.0,
                    later_evidence_ids=["T07"],
                    later_reasons=["later"],
                    later_evidence_visible_from={"T07": datetime.fromisoformat(at(11))},
                )
            ],
            [],
        )
    )
    try:
        amb_snap = client.get(
            queue + "/c1", params={"as_of": at(11), "method": "model"}
        ).json()
        save_legacy("legacy-ambig", amb_snap)
        assert (
            client.get(
                queue + "/c1/report",
                params={"as_of": at(11), "method": "model", "review_id": "legacy-ambig"},
            ).status_code
            == 409
        )
    finally:
        del app.dependency_overrides[get_detector]

    # 5. Bug 2 style late-relevance (T4 available_at 09:06 <= first_alert_at 09:10) MUST NOT match legacy snapshot.
    csv_b2 = _make_csv(
        "T1,P,A,2026-01-01T09:01:00Z,10000,INR,2026-01-01T09:01:00Z",
        "T2,A,B,2026-01-01T09:02:00Z,10000,INR,2026-01-01T09:02:00Z",
        "T3,B,C,2026-01-01T09:05:00Z,5000,INR,2026-01-01T09:10:00Z",
        "T4,Q,B,2026-01-01T09:06:00Z,1000,INR,2026-01-01T09:06:00Z",
        "T5,B,D,2026-01-01T09:12:00Z,5500,INR,2026-01-01T09:12:00Z",
    )
    q_b2 = upload(client, csv_b2)
    url_b2, snap_b2 = get_case(client, q_b2, 12)
    save_legacy("legacy-b2", snap_b2)
    assert (
        client.get(
            url_b2 + "/report",
            params={"as_of": at(12), "method": "rules", "review_id": "legacy-b2"},
        ).status_code
        == 409
    )

    # 6. Current snapshot with altered later_evidence_visible_from MUST return 409.
    cur_tampered = {**snap10, "later_evidence_visible_from": {"T07": at(11)}}
    store.save_review(
        {
            "review_id": "cur-tampered",
            "decision": "Needs context",
            "reason": "Current tampered.",
            "recorded_at": "2026-01-01T09:15:00+00:00",
        },
        cur_tampered,
    )
    assert (
        client.get(
            url10 + "/report",
            params={"as_of": at(10), "method": "rules", "review_id": "cur-tampered"},
        ).status_code
        == 409
    )


def _patch_replay_fixtures(tmp_path, monkeypatch, *, manifest_mut=None, csv_text=None):
    from api.app.routes import replay

    manifest = json.loads((ROOT / "contracts/replay.json").read_text(encoding="utf8"))
    if manifest_mut is not None:
        manifest_mut(manifest)
    (tmp_path / "replay.json").write_text(json.dumps(manifest), encoding="utf8")
    (tmp_path / "transfers.csv").write_text(
        DATA if csv_text is None else csv_text, encoding="utf8"
    )
    monkeypatch.setattr(replay, "FIXTURES", tmp_path)


def test_replay_rejects_invalid_opening_balance(client, tmp_path, monkeypatch):
    for opening in (
        {"A": 0, "B": 0, "C": 0},
        {"A": 199999, "B": 0, "C": 0},
        {"A": 200000, "B": 1, "C": 0},
        {"A": 200000, "B": 0, "C": 1},
    ):
        _patch_replay_fixtures(
            tmp_path,
            monkeypatch,
            manifest_mut=lambda m, o=opening: m.__setitem__("opening_paise", o),
        )
        res = client.post(REPLAY, json={}).json()
        assert res["available"] is False and res["scenarios"] == [] and res["reason"]


def test_replay_rejects_duplicate_external_payer(client, tmp_path, monkeypatch):
    tampered = DATA.replace(",P2,", ",P1,")
    _patch_replay_fixtures(tmp_path, monkeypatch, csv_text=tampered)
    res = client.post(REPLAY, json={}).json()
    assert res["available"] is False and res["scenarios"] == [] and res["reason"]


def test_replay_rejects_underfunded_original_t05_even_when_both_holds_block_t06(
    client, tmp_path, monkeypatch
):
    tampered = DATA.replace(",900000,", ",500000,")
    _patch_replay_fixtures(tmp_path, monkeypatch, csv_text=tampered)
    res = client.post(REPLAY, json={"hold_times": [at(5), at(6)]}).json()
    assert res["available"] is False and res["scenarios"] == [] and res["reason"]


@pytest.mark.parametrize(
    "old,new",
    [
        (",600000,", ",999999,"),
        (",600000,", ",599999,"),
        ("T01,P1,A,2026-01-01T09:00:00Z,250000,", "T01,P1,A,2026-01-01T09:00:00Z,249999,"),
    ],
)
def test_replay_rejects_tampered_source_amounts(client, tmp_path, monkeypatch, old, new):
    _patch_replay_fixtures(tmp_path, monkeypatch, csv_text=DATA.replace(old, new, 1))
    res = client.post(REPLAY, json={"onward_amount_paise": 600000}).json()
    assert res["available"] is False and res["scenarios"] == [] and res["reason"]


@pytest.mark.parametrize(
    "field,val",
    [
        ("paid_currency_scale", 3),
        ("received_currency_scale", None),
        ("paid_raw", "2500.00"),
        ("received_raw", "2500.00"),
    ],
)
def test_replay_rejects_unsupported_currency_scale_or_raw_amount(field, val):
    from api.app.ingestion import parse_custom_csv
    from api.replay.engine import Example, IncompleteLedger, check_example

    example = Example.model_validate_json((ROOT / "contracts/replay.json").read_bytes())
    rows = list(parse_custom_csv((ROOT / "contracts/transfers.csv").read_bytes()).transfers)
    rows[0] = rows[0].model_copy(update={field: val})
    with pytest.raises(IncompleteLedger):
        check_example(example, rows)


def test_replay_randomized_conservation_and_bounds_invariants(client):
    import random

    rng = random.Random(20261229)
    valid_holds = [at(m) for m in range(4, 14)]
    for _ in range(40):
        amount = rng.randint(600000, 900000)
        h1, h2 = sorted(rng.sample(valid_holds, 2))
        res = client.post(
            REPLAY, json={"onward_amount_paise": amount, "hold_times": [h1, h2]}
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["available"] is True
        early, late = body["scenarios"]
        assert body["disputed_difference_paise"] == early["disputed_paise"] - late["disputed_paise"]
        assert (
            body["legitimate_difference_paise"]
            == early["legitimate_paise"] - late["legitimate_paise"]
        )
        for scenario in (early, late):
            assert scenario["total_paise"] == 1200000
            expected_total = 200000
            for step in scenario["history"]:
                if step["transfer_id"] in {"T01", "T02", "T03", "T04"}:
                    expected_total += step["amount_paise"]
                bals = step["balances_paise"]
                assert min(bals.values()) >= 0
                assert sum(bals.values()) == expected_total
            assert expected_total == 1200000
            b_bal = scenario["balances_paise"]["B"]
            blocked_t06 = any(s["transfer_id"] == "T06" for s in scenario["skipped"])
            x = 0 if blocked_t06 else amount
            expected_rem = 900000 - x
            expected_disp = round(Fraction(expected_rem * 5, 6))
            expected_low = max(0, 700000 - x)
            expected_high = min(900000, expected_rem)
            assert b_bal == expected_rem
            assert scenario["disputed_paise"] == expected_disp
            assert scenario["legitimate_paise"] == expected_rem - expected_disp
            assert scenario["bounds_paise"] == [expected_low, expected_high]
            assert expected_low <= scenario["disputed_paise"] <= expected_high
    # Original source file remains untouched.
    assert (ROOT / "contracts/transfers.csv").read_text(encoding="utf8") == DATA


def test_openapi_schemas_and_cors_expose_content_disposition(client):
    spec = client.get("/openapi.json").json()
    expected = {
        ("/health", "get"): ["200"],
        ("/api/v1/runs", "post"): ["202", "409", "413", "422", "500"],
        ("/api/v1/runs/{run_id}", "get"): ["200", "404", "422", "500"],
        ("/api/v1/runs/{run_id}/cases", "get"): ["200", "404", "409", "422", "502"],
        ("/api/v1/runs/{run_id}/cases/{case_id}", "get"): ["200", "404", "409", "422", "502"],
        ("/api/v1/runs/{run_id}/cases/{case_id}/reviews", "post"): [
            "201",
            "404",
            "409",
            "422",
            "500",
            "502",
        ],
        ("/api/v1/runs/{run_id}/cases/{case_id}/report", "get"): [
            "200",
            "404",
            "409",
            "422",
            "500",
            "502",
        ],
        ("/api/v1/replay", "post"): ["200", "422"],
    }
    for (path, method), codes in expected.items():
        op = spec["paths"][path][method]
        for code in codes:
            schema = op["responses"][code]["content"]["application/json"]["schema"]
            assert schema != {}, f"Empty OpenAPI schema for {method.upper()} {path} {code}"

    origin = "http://127.0.0.1:3000"
    rep = client.get("/api/v1/runs/demo/cases/case-01/report", headers={"Origin": origin})
    assert rep.status_code == 200
    assert rep.headers.get("access-control-allow-origin") == origin
    assert "content-disposition" in rep.headers.get("access-control-expose-headers", "").lower()

    examples = json.loads((ROOT / "contracts/api_examples.json").read_text(encoding="utf8"))
    assert set(examples["endpoints"].keys()) == {
        "GET /health",
        "GET /api/v1/runs/demo/cases/case-01",
        "POST /api/v1/runs",
        "GET /api/v1/runs/{run_id}",
        "GET /api/v1/runs/{run_id}/cases",
        "GET /api/v1/runs/{run_id}/cases/{case_id}",
        "POST /api/v1/runs/{run_id}/cases/{case_id}/reviews",
        "GET /api/v1/runs/{run_id}/cases/{case_id}/report",
        "POST /api/v1/replay",
    }


def test_422_openapi_union_and_runtime_bodies(client):
    from pydantic import TypeAdapter

    from api.app.routes.schemas import DetailErrorResponse, ErrorResponse, ValidationErrorResponse

    spec = client.get("/openapi.json").json()
    union_adapter = TypeAdapter(DetailErrorResponse | ValidationErrorResponse)

    affected = [
        ("/api/v1/runs/{run_id}/cases", "get"),
        ("/api/v1/runs/{run_id}/cases/{case_id}", "get"),
        ("/api/v1/runs/{run_id}/cases/{case_id}/reviews", "post"),
        ("/api/v1/runs/{run_id}/cases/{case_id}/report", "get"),
        ("/api/v1/replay", "post"),
    ]
    for path, method in affected:
        schema = spec["paths"][path][method]["responses"]["422"]["content"]["application/json"][
            "schema"
        ]
        refs = {item.get("$ref") for item in schema.get("anyOf", [])}
        assert refs == {
            "#/components/schemas/DetailErrorResponse",
            "#/components/schemas/ValidationErrorResponse",
        }, f"Unexpected 422 schema for {method.upper()} {path}: {schema}"

    # /runs keeps its separate ErrorResponse envelope untouched.
    for path, method in [("/api/v1/runs", "post"), ("/api/v1/runs/{run_id}", "get")]:
        runs_schema = spec["paths"][path][method]["responses"]["422"]["content"][
            "application/json"
        ]["schema"]
        assert runs_schema == {"$ref": "#/components/schemas/ErrorResponse"}

    # Validate live business-rule 422s (string detail) and request-validation 422s (list detail).
    queue = upload(client)
    case_id = client.get(queue, params={"as_of": at(8)}).json()["cases"][0]["case_id"]
    url = f"{queue}/{case_id}"

    business_422s = [
        client.get(queue, params={"as_of": at(8), "method": "sample_rules"}),
        client.get(url, params={"as_of": at(8), "method": "sample_rules"}),
        client.post(
            url + "/reviews",
            json={
                "as_of": at(8),
                "method": "sample_rules",
                "decision": "Needs context",
                "reason": "Check.",
            },
        ),
        client.get(url + "/report", params={"as_of": at(8), "method": "sample_rules"}),
        client.post(REPLAY, json={"hold_times": [at(9), at(5)]}),
    ]
    for res in business_422s:
        assert res.status_code == 422
        validated = union_adapter.validate_python(res.json())
        assert isinstance(validated, DetailErrorResponse)

    validation_422s = [
        client.get(queue, params={"limit": 0}),
        client.get(url, params={"as_of": "2026-01-01T09:08:00"}),
        client.post(url + "/reviews", json={"decision": "Invalid"}),
        client.get(url + "/report", params={"as_of": "not-a-timestamp"}),
        client.post(REPLAY, json={"onward_amount_paise": 1}),
    ]
    for res in validation_422s:
        assert res.status_code == 422
        validated = union_adapter.validate_python(res.json())
        assert isinstance(validated, ValidationErrorResponse)

    # Confirm live /runs 422 still matches ErrorResponse.
    runs_422 = client.post(RUNS)
    assert runs_422.status_code == 422
    ErrorResponse.model_validate(runs_422.json())
