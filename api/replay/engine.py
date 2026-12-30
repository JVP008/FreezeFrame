"""A closed fictional INR ledger. No investigation or bank state is modified."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction

from pydantic import AwareDatetime, BaseModel, ConfigDict, StrictInt

from api.shared.models import NormalizedTransfer


class Example(BaseModel):
    model_config = ConfigDict(extra="forbid")
    example_id: str
    currency: str
    opening_paise: dict[str, StrictInt]
    complaint_at: AwareDatetime
    disputed_ids: list[str]
    expected_ids: list[str]
    end_at: AwareDatetime


class IncompleteLedger(ValueError):
    """The inputs do not support the assumptions of the B-only example."""


@dataclass
class Account:
    balance: int = 0
    disputed: Fraction = Fraction(0)
    minimum: int = 0
    maximum: int = 0

    def send(self, other: "Account", amount: int) -> None:
        if isinstance(amount, bool) or not isinstance(amount, int):
            raise ValueError("Transfer amount must be a strict integer in paise.")
        if amount < 0:
            raise ValueError("Transfer amount cannot be negative.")
        if other is self:
            raise ValueError("Self-transfers are not supported.")
        if amount > self.balance:
            raise ValueError("Insufficient funds for transfer.")
        if amount == 0:
            return
        # Marginal bounds for one payment. Account maxima cannot be added.
        share = self.disputed * amount / self.balance
        low = max(0, amount - (self.balance - self.minimum))
        high = min(amount, self.maximum)
        other.balance += amount
        other.disputed += share
        other.minimum += low
        other.maximum += high
        self.balance -= amount
        self.disputed -= share
        self.minimum = max(0, self.minimum - amount)
        self.maximum = min(self.maximum, self.balance)


_EXPECTED_OPENING_PAISE = {"A": 200000, "B": 0, "C": 0}
_EXPECTED_AMOUNTS_PAISE = [250000, 250000, 250000, 250000, 900000, 600000, 100000, 500000]


def check_example(example: Example, rows: Sequence[NormalizedTransfer]) -> None:
    if (
        example.example_id != "dispute-v1"
        or example.currency != "INR"
        or example.opening_paise != _EXPECTED_OPENING_PAISE
    ):
        raise IncompleteLedger("Opening balances do not match dispute-v1.")
    ids = [row.transfer_id for row in rows]
    if (
        ids != example.expected_ids
        or len(ids) != 8
        or len(set(ids)) != 8
        or ids[4:] != ["T05", "T06", "T07", "T08"]
        or len(example.disputed_ids) != 4
        or sorted(example.disputed_ids) != sorted(ids[:4])
    ):
        raise IncompleteLedger("Missing or inconsistent payment or dispute references.")
    if any(
        r.paid_currency != "INR"
        or r.received_currency != "INR"
        or r.paid_currency_scale != 2
        or r.received_currency_scale != 2
        or r.paid_raw is not None
        or r.received_raw is not None
        or r.paid_minor != r.received_minor
        or r.available_at > example.end_at
        for r in rows
    ):
        raise IncompleteLedger("A complete fee-free INR history (scale 2) is required.")
    if (
        any(
            r.sender_id in {"A", "B", "C", "X"}
            or r.receiver_id != "A"
            or r.available_at > example.complaint_at
            or r.occurred_at >= rows[4].occurred_at
            for r in rows[:4]
        )
        or len({r.sender_id for r in rows[:4]}) != 4
        or [(r.sender_id, r.receiver_id) for r in rows[4:]]
        != [("A", "B"), ("B", "C"), ("C", "A"), ("C", "X")]
        or not rows[4].occurred_at
        < example.complaint_at
        < rows[5].occurred_at
        < rows[6].occurred_at
        < rows[7].occurred_at
        <= example.end_at
    ):
        raise IncompleteLedger("Unexpected payment order, payers or account history.")

    # Independently verify the original unheld ledger is funded and conserved.
    balances = {**example.opening_paise, "X": 0}
    expected_total = sum(example.opening_paise.values())
    for row in rows:
        if row.transfer_id in example.disputed_ids:
            balances[row.receiver_id] += row.paid_minor
            expected_total += row.paid_minor
        else:
            if balances[row.sender_id] < row.paid_minor:
                raise IncompleteLedger("Original unheld ledger is underfunded.")
            balances[row.sender_id] -= row.paid_minor
            balances[row.receiver_id] += row.paid_minor
        if min(balances.values()) < 0 or sum(balances.values()) != expected_total:
            raise IncompleteLedger("Original unheld ledger failed conservation.")

    if [row.paid_minor for row in rows] != _EXPECTED_AMOUNTS_PAISE:
        raise IncompleteLedger("Source payment amounts do not match dispute-v1.")


def simulate(
    example: Example, rows: Sequence[NormalizedTransfer], amount: int, hold: datetime
) -> dict:
    if not rows:
        raise IncompleteLedger("Ledger history cannot be empty.")
    if isinstance(amount, bool) or not isinstance(amount, int) or amount < 0:
        raise ValueError("Onward transfer amount must be a non-negative strict integer in paise.")
    if not isinstance(hold, datetime) or hold.tzinfo is None or hold.utcoffset() is None:
        raise ValueError("Hold time must be a timezone-aware datetime.")
    accounts = {name: Account(balance) for name, balance in example.opening_paise.items()}
    accounts["X"] = Account()  # External exit counted exactly once.
    total = sum(example.opening_paise.values())
    disputed = 0
    skipped = []
    history = []
    for row in rows:
        value = amount if row.transfer_id == "T06" else row.paid_minor
        reason = None
        if row.transfer_id in example.disputed_ids:
            # Retrospective attribution using the complaint, never a detector input.
            account = accounts[row.receiver_id]
            account.balance += value
            account.disputed += value
            account.minimum += value
            account.maximum += value
            total += value
            disputed += value
        elif row.sender_id == "B" and row.occurred_at >= hold:
            reason = "outgoing_hold"
        elif accounts[row.sender_id].balance < value:
            if not skipped:
                raise IncompleteLedger("The unheld history is underfunded.")
            reason = "insufficient_funds"
        else:
            accounts[row.sender_id].send(accounts[row.receiver_id], value)
        if reason:
            skipped.append({"transfer_id": row.transfer_id, "reason": reason})
        balances = {name: a.balance for name, a in accounts.items()}
        if (
            min(balances.values()) < 0
            or sum(balances.values()) != total
            or sum(a.disputed for a in accounts.values()) != disputed
        ):
            raise ArithmeticError("Ledger conservation failed")
        history.append(
            {
                "transfer_id": row.transfer_id,
                "occurred_at": row.occurred_at,
                "amount_paise": value,
                "skipped_reason": reason,
                "balances_paise": balances,
            }
        )

    b = accounts["B"]
    estimate = round(b.disputed)  # nearest paisa, ties to even, only at output
    return {
        "hold_at": hold,
        "balances_paise": balances,
        "total_paise": total,
        "disputed_paise": estimate,
        "legitimate_paise": b.balance - estimate,
        "bounds_paise": [b.minimum, b.maximum],
        "skipped": skipped,
        "history": history,
    }
