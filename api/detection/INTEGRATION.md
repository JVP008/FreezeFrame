# Graph Intelligence Integration Guide (`api/detection/`)

Pure Python stdlib implementation (`graph-intelligence-v1`) with zero external graph dependencies (no `networkx`, `python-louvain`, or `numpy` required).

## Drop-in Wiring for `api/app/detector_adapter.py` (Pranay)

To replace the rules-only baseline with the graph intelligence engine:

```python
from api.detection import get_graph_detector

def get_detector() -> Detector:
    """FastAPI dependency returning the reviewed graph-intelligence detector."""
    return get_graph_detector()
```

Or configure standalone cycle/split findings explicitly:

```python
from api.detection import make_graph_detector

detector = make_graph_detector(
    seed=42,
    include_standalone_cycles=True,   # opt-in: surface pure cycles without relays
    include_standalone_splits=False,  # opt-in: surface standalone smurfing splits
)
```

`graph_detector` strictly satisfies `api.app.detector_adapter.Detector`:
- Signature: `(rows: Sequence[NormalizedTransfer], *, as_of: datetime, method: str) -> Detection`
- Preserves existing `relay-<sha256[:24]>` case IDs for two-stage relays.
- Returns `Finding` objects compatible with all `api/app/routes/investigations.py` snapshot, review (`409` mismatch), and export checks:
  - `evidence_ids`: initial evidence only (every `available_at <= first_alert_at`)
  - `later_evidence_ids` + `later_evidence_visible_from`: exact UTC relevance timestamps (`first_alert_at < vf <= as_of` and `vf >= payment.available_at`)
  - `reasons` (`first_reasons`): immutable across later arrivals; merchant context is evaluated strictly from edges visible at `clock`
  - `method == "model"`: transparently falls back to `"rules"` with explicit warning `"Trained model unavailable. Ranked using graph rules."`

## Full Analytics Public API

For extended responses (communities, proximity, multi-hop traces, fan-in/fan-out, splits, truncation metadata), call `analyze_graph(...)` directly:

```python
from api.detection import (
    analyze_graph,
    build_multigraph,
    compute_risk_proximity,
    detect_communities,
    detect_fan_in,
    detect_fan_out,
    detect_ordered_cycles,
    detect_relays,
    detect_splits,
    trace_multi_hop,
)

result = analyze_graph(rows, as_of=clock, seed=42)
# result.multigraph        -> TransactionMultigraph (parallel edges preserved)
# result.relays            -> RelayDetectionResult (two-stage + multi-stage)
# result.cycles            -> CycleDetectionResult (strictly time-ordered, max 6 hops)
# result.fan_in            -> tuple[FanInFinding, ...] (with MerchantContext, never proof)
# result.fan_out           -> tuple[FanOutFinding, ...] (contextual only)
# result.splits            -> tuple[SplitFinding, ...] (1 incoming -> >=2 smaller outgoing)
# result.communities       -> CommunityResult (seeded Louvain, modularity, account->comm-NNN)
# result.risk_proximity    -> RiskProximityResult (exact 0.5 ** shortest_hop, NOT probability)
# result.traces            -> dict[str, MultiHopTrace] (truncated, truncation_reason, inspected_transfers)
# result.truncated / result.truncation_reasons / result.warnings
```

## SRS Requirements Verified

| SRS ID | Requirement | Implementation |
| --- | --- | --- |
| IN-05 | Both `occurred_at <= as_of` and `observed_at <= as_of` (`available_at <= as_of`) | `api/detection/graph.py:build_multigraph` |
| GR-01 | Directed multigraph preserving parallel edges | `api/detection/graph.py:TransactionMultigraph` |
| GR-02 | Seeded Louvain on payment-count-weighted undirected projection | `api/detection/community.py:detect_communities` |
| GR-03 | Relay detection (50–125% inclusive, 15-min window) + merchant context | `api/detection/detectors.py:detect_relays`, `detect_fan_in` |
| GR-04 | Strictly increasing time-ordered cycles, stop at closure | `api/detection/detectors.py:detect_ordered_cycles` |
| GR-05 | Multi-hop cap: max 6 hops & max 200 inspected transfers per start + truncation warnings | `api/detection/multihop.py:trace_multi_hop` |
| GR-06 | Risk proximity `0.5 ** shortest_valid_ordered_hop_count`, never summed, NOT a probability | `api/detection/risk_proximity.py:compute_risk_proximity` |
| DET-01 | Exact `Fraction`/integer ratio checks per `(currency, scale)` bucket | `api/detection/detectors.py` |
| DET-02 | Immutable initial evidence, replay credit availability, stable `case_id` | `api/detection/engine.py` |

## Limitations & Safety Notes

- Multi-currency transfers and rows with `currency_scale is None` or `paid_minor != received_minor` are never silently summed or converted; they emit partial-coverage warnings.
- Fan-in, fan-out, merchant context, and splitting signals are contextual only and never prove wrongdoing.
- Risk proximity is strictly graph distance proximity (`0.5 ** hops`), never a calibrated fraud probability.
- Community detection operates on an undirected projection for grouping only; directed edge records remain intact and community membership never merges cases.
