"""Replaceable detector boundary and a bounded rules-only baseline for local testing."""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from hashlib import sha256
from itertools import groupby
from typing import Protocol

from api.shared.models import NormalizedTransfer as Payment

WINDOW = timedelta(minutes=15)
GROUP_WINDOW = timedelta(minutes=60)
SCAN_LIMIT = 200


@dataclass
class Finding:
    case_id: str
    first_alert_at: datetime
    anchor_accounts: list[str]
    evidence_ids: list[str]
    reasons: list[str]
    score: int | float
    later_evidence_ids: list[str] = field(default_factory=list)
    later_reasons: list[str] = field(default_factory=list)
    later_evidence_visible_from: dict[str, datetime] = field(default_factory=dict)


@dataclass
class Detection:
    method: str
    version: str
    findings: list[Finding]
    warnings: list[str]


class Detector(Protocol):
    def __call__(self, rows: Sequence[Payment], *, as_of: datetime, method: str) -> Detection:
        """Use only supplied visible rows. All IDs must refer to this run."""
        ...


def _qualified(first: Payment, second: Payment, incoming: dict):
    """Replay credit arrivals so a late record cannot rewrite the first alert."""
    credits = [
        r
        for hop in (first, second)
        for r in incoming[hop.sender_id]
        if hop.occurred_at - WINDOW <= r.occurred_at < hop.occurred_at
        and r.sender_id != r.receiver_id
    ]
    earliest = max(first.available_at, second.available_at)
    totals = defaultdict(int)
    observed = []
    for clock, batch in groupby(
        sorted(credits, key=lambda p: p.available_at), key=lambda p: max(earliest, p.available_at)
    ):
        for r in batch:
            totals[r.receiver_id] += r.received_minor
            observed.append(r)
        if all(
            2 * h.paid_minor >= totals[h.sender_id] > 0
            and 4 * h.paid_minor <= 5 * totals[h.sender_id]
            for h in (first, second)
        ):
            return clock, observed, totals
    return None


def relay_rules(rows: Sequence[Payment], *, as_of: datetime, method: str) -> Detection:
    """Only rapid two-stage INR relays. Jayesh's model can replace this provider."""
    warnings = ["Rules only. A merchant settlement can resemble a relay. Check source payments."]
    if method == "model":
        warnings.append("Trained model unavailable. Ranked using relay rules.")
        method = "rules"
    incoming, outgoing = defaultdict(list), defaultdict(list)
    partial = False
    usable = []
    for p in sorted(rows, key=lambda r: (r.available_at, r.transfer_id)):
        if p.available_at > as_of:
            continue
        if (
            p.paid_currency != "INR"
            or p.received_currency != "INR"
            or p.paid_currency_scale != 2
            or p.received_currency_scale != 2
            or p.paid_minor != p.received_minor
        ):
            partial = True
            continue
        if max(len(incoming[p.receiver_id]), len(outgoing[p.sender_id])) >= SCAN_LIMIT:
            partial = True
            continue
        incoming[p.receiver_id].append(p)
        outgoing[p.sender_id].append(p)
        usable.append(p)

    candidates = []
    # Bound the fallback on very dense inputs. Never report a partial search as clean.
    budget = 200_000
    for second in usable:
        if budget <= 0:
            break
        for first in incoming[second.sender_id]:
            budget -= 1
            if budget <= 0:
                partial = True
                break
            if len({first.sender_id, second.sender_id, second.receiver_id}) < 3:
                continue
            if not timedelta(0) < second.occurred_at - first.occurred_at <= WINDOW:
                continue
            budget -= len(incoming[first.sender_id]) + len(incoming[second.sender_id])
            if budget < 0:
                partial = True
                break
            result = _qualified(first, second, incoming)
            if result:
                clock, credits, totals = result
                candidates.append((clock, first, second, credits, totals))

    if partial:
        warnings.append("Partial coverage. Search limit or incompatible currency or scale.")
    groups: list[dict] = []
    for clock, first, second, credits, totals in sorted(
        candidates, key=lambda c: (c[0], c[1].transfer_id, c[2].transfer_id)
    ):
        a, b, c = first.sender_id, second.sender_id, second.receiver_id
        core = {first.transfer_id, second.transfer_id}
        group = next(
            (g for g in groups if clock - g["first_alert_at"] <= GROUP_WINDOW and g["core"] & core),
            None,
        )
        if group is None:
            key = f"{len(first.transfer_id)}:{first.transfer_id}{second.transfer_id}"
            group = {
                "case_id": "relay-" + sha256(key.encode()).hexdigest()[:24],
                "first_alert_at": clock,
                "anchor_accounts": [a, b],
                "core": set(core),
                "initial_ids": [],
                "initial_seen": set(),
                "later_payments": {},
                "later_visible_from": {},
                "initial_reasons": [],
                "later_reasons": [],
                "reason_seen": set(),
                "anchor_senders": set(),
            }
            groups.append(group)
        else:
            group["core"].update(core)

        alert_at = group["first_alert_at"]
        initial_seen = group["initial_seen"]
        later_payments = group["later_payments"]
        later_visible_from = group["later_visible_from"]
        reason_seen = group["reason_seen"]

        def _add_payment(payment: Payment, *, is_initial: bool, relevant_at: datetime) -> None:
            tid = payment.transfer_id
            if tid in initial_seen or tid in later_payments:
                return
            if is_initial:
                initial_seen.add(tid)
                group["initial_ids"].append(tid)
            else:
                later_payments[tid] = payment
                later_visible_from[tid] = relevant_at

        def _add_reason(text: str, *, is_initial: bool) -> None:
            if text in reason_seen:
                return
            reason_seen.add(text)
            if is_initial:
                group["initial_reasons"].append(text)
            else:
                group["later_reasons"].append(text)

        relay_is_initial = clock <= alert_at
        ordered = sorted(credits + [second], key=lambda p: (p.occurred_at, p.transfer_id))
        for payment in ordered:
            _add_payment(
                payment,
                is_initial=relay_is_initial and payment.available_at <= alert_at,
                relevant_at=max(clock, payment.available_at),
            )
            if payment.receiver_id == group["anchor_accounts"][0]:
                group["anchor_senders"].add(payment.sender_id)

        for h in (first, second):
            _add_reason(
                f"{h.sender_id} forwarded {100 * h.paid_minor // totals[h.sender_id]}% "
                f"of recent credits via {h.transfer_id} ({h.paid_minor} paise).",
                is_initial=relay_is_initial,
            )

        for p in sorted(outgoing[c], key=lambda r: (r.occurred_at, r.transfer_id)):
            if p.sender_id == p.receiver_id:
                continue
            if not timedelta(0) < p.occurred_at - second.occurred_at <= WINDOW:
                continue
            if p.receiver_id == a:
                reason = f"Ordered loop closed by {p.transfer_id} from {c} to {a}."
            else:
                reason = f"{c} forwarded funds in {p.transfer_id}. Attribution is unknown."
            follow_is_initial = relay_is_initial and p.available_at <= alert_at
            _add_payment(
                p,
                is_initial=follow_is_initial,
                relevant_at=max(clock, p.available_at),
            )
            _add_reason(reason, is_initial=follow_is_initial)

    findings = []
    for group in groups:
        later_ids = [
            p.transfer_id
            for p in sorted(
                group["later_payments"].values(), key=lambda r: (r.occurred_at, r.transfer_id)
            )
        ]
        visible_from = {tid: group["later_visible_from"][tid] for tid in sorted(later_ids)}
        all_reasons = group["initial_reasons"] + group["later_reasons"]
        has_loop = any(r.startswith("Ordered loop") for r in all_reasons)
        score = len(group["anchor_senders"]) if method == "sender_count" else 1 + int(has_loop)
        findings.append(
            Finding(
                group["case_id"],
                group["first_alert_at"],
                group["anchor_accounts"],
                group["initial_ids"],
                group["initial_reasons"],
                score,
                later_ids,
                group["later_reasons"],
                visible_from,
            )
        )
    return Detection(method, "relay-rules-v1", findings, warnings)


def get_detector() -> Detector:
    """FastAPI dependency returning the reviewed graph-intelligence detector.

    Lazy import avoids a circular dependency because `api.detection.engine`
    imports `Detection` and `Finding` from this module.
    """
    from api.detection import get_graph_detector

    return get_graph_detector()
