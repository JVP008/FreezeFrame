"""Pure-Python directed transaction multigraph preserving parallel edges and as-of visibility.

Implements SRS GR-01 and IN-05:
- One directed edge per visible transfer; parallel transfers between identical accounts
  are never collapsed.
- Strict visibility filter: BOTH occurred_at <= as_of AND observed_at <= as_of
  (equivalently available_at <= as_of in UTC).
- Deterministic ordering: accounts sorted lexicographically; edges sorted by
  (occurred_at, available_at, transfer_id).
- Mixed currencies and missing/differing currency scales are never silently summed.
"""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime

from api.shared.models import NormalizedTransfer

CurrencyBucket = tuple[str, int]


def ensure_utc(value: datetime, *, field_name: str = "timestamp") -> datetime:
    """Validate timezone awareness and normalize a datetime to UTC."""
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field_name} must include an explicit timezone offset.")
    return value.astimezone(UTC)


@dataclass(frozen=True)
class TransferEdge:
    """Immutable directed edge representing a single visible payment."""

    transfer_id: str
    sender_id: str
    receiver_id: str
    occurred_at: datetime
    observed_at: datetime
    available_at: datetime
    paid_minor: int
    paid_currency: str
    paid_currency_scale: int | None
    received_minor: int
    received_currency: str
    received_currency_scale: int | None
    paid_raw: str | None
    received_raw: str | None
    source_row_id: str
    observed_at_assumed: bool

    @property
    def is_self_transfer(self) -> bool:
        return self.sender_id == self.receiver_id

    @property
    def sort_key(self) -> tuple[datetime, datetime, str]:
        return (self.occurred_at, self.available_at, self.transfer_id)

    @property
    def paid_bucket(self) -> CurrencyBucket | None:
        if self.paid_currency_scale is None:
            return None
        return (self.paid_currency, self.paid_currency_scale)

    @property
    def received_bucket(self) -> CurrencyBucket | None:
        if self.received_currency_scale is None:
            return None
        return (self.received_currency, self.received_currency_scale)

    @property
    def is_same_currency_and_scale(self) -> bool:
        return (
            self.paid_bucket is not None
            and self.paid_bucket == self.received_bucket
        )

    @property
    def is_conservative_same_amount(self) -> bool:
        return self.is_same_currency_and_scale and self.paid_minor == self.received_minor


def edge_from_transfer(payment: NormalizedTransfer) -> TransferEdge:
    """Convert a canonical NormalizedTransfer into an immutable TransferEdge."""
    occurred_utc = ensure_utc(payment.occurred_at, field_name="occurred_at")
    observed_utc = ensure_utc(payment.observed_at, field_name="observed_at")
    available_utc = (
        ensure_utc(payment.available_at, field_name="available_at")
        if payment.available_at is not None
        else max(occurred_utc, observed_utc)
    )
    expected_available = max(occurred_utc, observed_utc)
    if available_utc != expected_available:
        raise ValueError(
            f"Transfer {payment.transfer_id} has available_at != max(occurred_at, observed_at)."
        )
    return TransferEdge(
        transfer_id=payment.transfer_id,
        sender_id=payment.sender_id,
        receiver_id=payment.receiver_id,
        occurred_at=occurred_utc,
        observed_at=observed_utc,
        available_at=available_utc,
        paid_minor=payment.paid_minor,
        paid_currency=payment.paid_currency,
        paid_currency_scale=payment.paid_currency_scale,
        received_minor=payment.received_minor,
        received_currency=payment.received_currency,
        received_currency_scale=payment.received_currency_scale,
        paid_raw=payment.paid_raw,
        received_raw=payment.received_raw,
        source_row_id=payment.source_row_id,
        observed_at_assumed=payment.observed_at_assumed,
    )


class TransactionMultigraph:
    """Immutable directed transaction multigraph filtered to a single UTC cutoff."""

    def __init__(
        self,
        *,
        as_of: datetime,
        edges: Iterable[TransferEdge],
        excluded_future_count: int = 0,
        warnings: Iterable[str] = (),
    ) -> None:
        self._as_of = ensure_utc(as_of, field_name="as_of")
        ordered_edges = tuple(sorted(edges, key=lambda edge: edge.sort_key))

        seen_ids: set[str] = set()
        for edge in ordered_edges:
            if edge.transfer_id in seen_ids:
                raise ValueError(f"Duplicate transfer_id in multigraph: {edge.transfer_id}")
            seen_ids.add(edge.transfer_id)
            if edge.occurred_at > self._as_of or edge.observed_at > self._as_of:
                raise ValueError(
                    f"Edge {edge.transfer_id} is not visible at as_of={self._as_of.isoformat()}."
                )

        outgoing_map: dict[str, list[TransferEdge]] = defaultdict(list)
        incoming_map: dict[str, list[TransferEdge]] = defaultdict(list)
        pair_map: dict[tuple[str, str], list[TransferEdge]] = defaultdict(list)
        edge_index: dict[str, TransferEdge] = {}
        account_set: set[str] = set()

        for edge in ordered_edges:
            edge_index[edge.transfer_id] = edge
            account_set.add(edge.sender_id)
            account_set.add(edge.receiver_id)
            outgoing_map[edge.sender_id].append(edge)
            incoming_map[edge.receiver_id].append(edge)
            pair_map[(edge.sender_id, edge.receiver_id)].append(edge)

        self._edges: tuple[TransferEdge, ...] = ordered_edges
        self._accounts: tuple[str, ...] = tuple(sorted(account_set))
        self._edge_index: dict[str, TransferEdge] = edge_index
        self._outgoing: dict[str, tuple[TransferEdge, ...]] = {
            acct: tuple(items) for acct, items in outgoing_map.items()
        }
        self._incoming: dict[str, tuple[TransferEdge, ...]] = {
            acct: tuple(items) for acct, items in incoming_map.items()
        }
        self._pair_edges: dict[tuple[str, str], tuple[TransferEdge, ...]] = {
            pair: tuple(items) for pair, items in pair_map.items()
        }
        self._excluded_future_count = excluded_future_count
        self._warnings: tuple[str, ...] = tuple(warnings)

    @property
    def as_of(self) -> datetime:
        return self._as_of

    @property
    def accounts(self) -> tuple[str, ...]:
        """All account IDs participating in visible edges, sorted deterministically."""
        return self._accounts

    @property
    def edges(self) -> tuple[TransferEdge, ...]:
        """All visible edges sorted by (occurred_at, available_at, transfer_id)."""
        return self._edges

    @property
    def edge_count(self) -> int:
        return len(self._edges)

    @property
    def account_count(self) -> int:
        return len(self._accounts)

    @property
    def excluded_future_count(self) -> int:
        return self._excluded_future_count

    @property
    def warnings(self) -> tuple[str, ...]:
        return self._warnings

    def has_account(self, account_id: str) -> bool:
        return account_id in self._outgoing or account_id in self._incoming

    def edge_by_id(self, transfer_id: str) -> TransferEdge | None:
        return self._edge_index.get(transfer_id)

    def outgoing(self, account_id: str, *, include_self_loops: bool = True) -> tuple[TransferEdge, ...]:
        edges = self._outgoing.get(account_id, ())
        if include_self_loops:
            return edges
        return tuple(edge for edge in edges if not edge.is_self_transfer)

    def incoming(self, account_id: str, *, include_self_loops: bool = True) -> tuple[TransferEdge, ...]:
        edges = self._incoming.get(account_id, ())
        if include_self_loops:
            return edges
        return tuple(edge for edge in edges if not edge.is_self_transfer)

    def parallel_edges(self, sender_id: str, receiver_id: str) -> tuple[TransferEdge, ...]:
        """Return every distinct visible transfer from sender_id to receiver_id."""
        return self._pair_edges.get((sender_id, receiver_id), ())

    def paid_currencies(self) -> tuple[str, ...]:
        return tuple(sorted({edge.paid_currency for edge in self._edges}))

    def received_currencies(self) -> tuple[str, ...]:
        return tuple(sorted({edge.received_currency for edge in self._edges}))

    def currency_buckets(self) -> tuple[CurrencyBucket | None, ...]:
        buckets = {edge.paid_bucket for edge in self._edges} | {
            edge.received_bucket for edge in self._edges
        }
        return tuple(sorted(buckets, key=lambda b: ("" if b is None else b[0], -1 if b is None else b[1])))

    def totals_by_currency(
        self,
        edges: Iterable[TransferEdge],
        *,
        side: str = "paid",
    ) -> dict[CurrencyBucket, int]:
        """Sum integer minor units strictly within each (currency, scale) bucket.

        Rows with unknown scale (None) are excluded and never coerced or mixed.
        """
        if side not in ("paid", "received"):
            raise ValueError("side must be 'paid' or 'received'.")
        totals: dict[CurrencyBucket, int] = defaultdict(int)
        for edge in edges:
            bucket = edge.paid_bucket if side == "paid" else edge.received_bucket
            if bucket is None:
                continue
            amount = edge.paid_minor if side == "paid" else edge.received_minor
            totals[bucket] += amount
        return dict(sorted(totals.items()))

    def undirected_projection_weights(self) -> dict[tuple[str, str], int]:
        """Undirected projection weighted by visible non-self payment counts (SRS GR-02).

        Parallel directed edges (in either direction) each increment the pair count by 1.
        Directed edge records remain intact in the multigraph.
        """
        weights: dict[tuple[str, str], int] = defaultdict(int)
        for edge in self._edges:
            if edge.is_self_transfer:
                continue
            u, v = (edge.sender_id, edge.receiver_id) if edge.sender_id < edge.receiver_id else (edge.receiver_id, edge.sender_id)
            weights[(u, v)] += 1
        return dict(sorted(weights.items()))


def build_multigraph(
    rows: Iterable[NormalizedTransfer],
    *,
    as_of: datetime,
) -> TransactionMultigraph:
    """Build a deterministic directed multigraph strictly visible at `as_of` (UTC).

    Enforces SRS IN-05: a transfer is included only when BOTH occurred_at <= as_of
    AND observed_at <= as_of (equivalently available_at <= as_of).
    """
    cutoff = ensure_utc(as_of, field_name="as_of")
    visible_edges: list[TransferEdge] = []
    excluded_future = 0
    seen_ids: dict[str, TransferEdge] = {}
    warnings: list[str] = []
    has_missing_scale = False
    currencies_seen: set[str] = set()

    for payment in rows:
        edge = edge_from_transfer(payment)
        if edge.occurred_at > cutoff or edge.observed_at > cutoff or edge.available_at > cutoff:
            excluded_future += 1
            continue
        existing = seen_ids.get(edge.transfer_id)
        if existing is not None:
            if existing == edge:
                continue
            raise ValueError(
                f"Conflicting duplicate transfer_id {edge.transfer_id!r} encountered during graph build."
            )
        seen_ids[edge.transfer_id] = edge
        visible_edges.append(edge)
        currencies_seen.add(edge.paid_currency)
        currencies_seen.add(edge.received_currency)
        if edge.paid_currency_scale is None or edge.received_currency_scale is None:
            has_missing_scale = True

    if len(currencies_seen) > 1:
        warnings.append(
            f"Multiple currencies present ({', '.join(sorted(currencies_seen))}). "
            "Amounts are aggregated strictly per (currency, scale) and never combined."
        )
    if has_missing_scale:
        warnings.append(
            "One or more transfers have an unknown currency scale. "
            "Cross-scale ratios and sums are marked unavailable."
        )

    return TransactionMultigraph(
        as_of=cutoff,
        edges=visible_edges,
        excluded_future_count=excluded_future,
        warnings=warnings,
    )
