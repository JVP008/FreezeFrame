# Proposed `GET /api/v1/evaluations` Contract (`evaluation-v1`)

> **Owner:** Evaluation (`evaluation/`) · **Consumers:** Pranay (`api/app/routes/`), Vedant (`web/`), Anuja (holdout runner)  
> **SRS Coverage:** EV-01, EV-02, EV-03, EV-04, DET-03, AT-05  
> **Important:** Do **not** fabricate holdout benchmark numbers. Synthetic smoke outputs always set `"is_synthetic": true` and `"split": "synthetic_fixture"`. Final holdout evaluation remains under Anuja's control.

---

## 1. Endpoint Specification

| Field | Value |
| --- | --- |
| Method & Path | `GET /api/v1/evaluations` |
| Optional Query Params | `evaluation_id: str \| None` (fetch specific stored evaluation), `run_id: str \| None`, `dataset_scope: "custom_case_ranking" \| "ibm_transfer_coverage" \| None` |
| Success Status | `200 OK` (returns JSON matching `EvaluationReport` below) |
| Empty / Not Found | `404 Not Found` (`{"detail": "No completed evaluation found."}`) when no real/stored evaluation matches the filter — never silently substitute synthetic data! |
| Invalid Query Param | `422 Unprocessable Entity` (FastAPI validation error body) |

Strict rules for API & UI consumers:
1. **Never mix scopes.** `custom_case_ranking` (ring recall, review precision, duplicate reviews, legitimate/merchant control hours) and `ibm_transfer_coverage` (transfer-level coverage, reviews with labeled evidence, 24h context exclusion) are strictly separate reports. Never infer ring/account labels from IBM transfer labels.
2. **Never coerce `null` ratios to `0.0` or `NaN`.** When `denominator == 0`, `value` is `null` and `status` is `"unavailable_empty_denominator"`. Display `"Unavailable (0/0)"` in the UI.
3. **Never hide fallbacks.** When `requested_method == "model"` falls back to `"rules"`, show `fallback_used: true`, `fallback_reason`, `acceptance_status: "incomplete_model_fallback"`, and top-level `status: "incomplete"`.
4. **Always surface `is_synthetic` and `split`.** UI must render a visible badge whenever `is_synthetic === true`.
5. **Never expose held-out answer keys.** Only `answer_key_sha256` (non-reversible digest) is included in the API response.
6. **Exact JSON discipline.** All responses are emitted with `allow_nan=False`.
7. **Unmeasured precomputed runtime.** When scoring frozen precomputed JSON without a recorded `runtime_ms`, the evaluator reports `runtime_ms: 0.0` paired with a method warning (`"runtime_ms unmeasured for precomputed output; reported as 0.0."`) so consumers do not mistake it for instantaneous execution.

---

## 2. Top-Level Response Envelope (`evaluation-v1`)

| Field | Type | Notes |
| --- | --- | --- |
| `schema_version` | `string` | Fixed `"evaluation-v1"` |
| `evaluation_id` | `string` | Unique evaluation identifier |
| `run_id` | `string` | Evaluated run ID (excludes `"demo"` by default per EV-01) |
| `dataset_scope` | `"custom_case_ranking" \| "ibm_transfer_coverage"` | Strict separation |
| `split` | `"dev" \| "validation" \| "holdout" \| "synthetic_fixture"` | Synthetic inputs forbidden from `"holdout"` |
| `is_synthetic` | `boolean` | Explicit synthetic marker |
| `source` | `string` | e.g. `"custom_csv"`, `"ibm_amlworld"`, `"synthetic_fixture"` |
| `generated_at` | `string` (UTC ISO-8601) | When report was computed |
| `as_of` | `string` (UTC ISO-8601) | Evaluation cutoff (distinct from `first_alert_at`) |
| `window_start` | `string` (UTC ISO-8601) | Start of scored window (inclusive) |
| `window_end` | `string` (UTC ISO-8601) | End of scored window (exclusive) |
| `context_start` | `string \| null` | IBM only: context start (inclusive) |
| `context_end` | `string \| null` | IBM only: context end (exclusive; `<= window_start`) |
| `window_extended` | `boolean` | IBM only: `true` if extended past initial 24h |
| `extension_days` | `integer` | IBM only: number of 24h extensions |
| `extension_reason` | `string \| null` | IBM only: reason for extension |
| `review_budget_per_hour` | `integer` | Default `5` (SRS EV-02) |
| `budget_override_used` | `boolean` | `true` only when caller explicitly overrode cap > 5 |
| `tie_break_rule` | `string` | Fixed `"score_desc,first_alert_at_asc,case_id_asc"` |
| `candidate_pool_sha256` | `string` | SHA-256 proving identical candidates across all methods |
| `candidate_count` | `integer` | Total shared candidates evaluated |
| `evaluated_hours_utc` | `string[]` | UTC hour buckets covered |
| `source_metadata` | `object` | Non-label dataset metadata (release, seeds, notes) |
| `answer_key_sha256` | `string \| null` | SHA-256 digest of held-out key (never raw keys) |
| `status` | `"complete" \| "incomplete" \| "blocked"` | `"incomplete"` if any fallback or empty denominator |
| `acceptance_notes` | `string[]` | Human-readable acceptance flags |
| `warnings` | `string[]` | Non-fatal warnings (synthetic, fallback, override, sample size) |
| `exclusions` | `string[]` | Explicit exclusions (demo run, context window, answer key) |
| `limitations` | `string[]` | Scope limitations |
| `methods` | `CustomMethodResult[] \| IbmMethodResult[]` | Strictly typed by `dataset_scope` |
| `total_runtime_ms` | `number` | Non-negative monotonic wall-clock total ms |

### `MetricRatio` Sub-Object

```json
{
  "numerator": 1,
  "denominator": 2,
  "value": 0.5,
  "status": "ok",
  "note": null
}
```

Empty denominator example:

```json
{
  "numerator": 0,
  "denominator": 0,
  "value": null,
  "status": "unavailable_empty_denominator",
  "note": "No reviews selected within budget."
}
```

---

## 3. Method Result Shapes

### A. `CustomMethodResult` (`dataset_scope == "custom_case_ranking"`)

- Identity & Fallback: `requested_method`, `actual_method`, `fallback_used`, `fallback_reason`, `model_available`, `model_version`, `feature_version`, `acceptance_status`, `runtime_ms`
- Counts: `candidate_count`, `selected_reviews`, `reviews_with_new_credit`, `duplicate_review_hits`, `false_positive_reviews`, `distinct_credited_rings`, `planted_rings_total`, `missed_planted_rings`, `unbudgeted_legitimate_hour_candidates`
- Ratios (`MetricRatio`): `ring_recall`, `review_precision`, `duplicate_rate`, `false_positive_rate`, `legitimate_hours_flagged`, `legitimate_control_pass_rate`, `merchant_controls_flagged`, `merchant_control_pass_rate`
- Lists: `credited_ring_ids`, `missed_ring_ids`, `flagged_legitimate_hours`
- Diagnostics: `sample_miss`, `sample_false_alert`, `sample_duplicate_review` (`{kind, identifier, reason, details} | null`)
- Audit trail: `decisions` (ordered list of `{hour_utc, rank, case_id, score, first_alert_at, outcome, matched_ring_id, jaccard_numerator, jaccard_denominator, matched_transfer_ids}`)
- Warnings: `warnings`

### B. `IbmMethodResult` (`dataset_scope == "ibm_transfer_coverage"`)

- Identity & Fallback: `requested_method`, `actual_method`, `fallback_used`, `fallback_reason`, `model_available`, `model_version`, `feature_version`, `acceptance_status`, `runtime_ms`
- Counts: `candidate_count`, `selected_reviews`, `distinct_labeled_transfers_hit`, `in_window_labeled_transfers_total`, `excluded_context_labeled_transfers_seen`
- Ratios (`MetricRatio`): `transfer_coverage`, `reviews_with_labeled_evidence`
- Diagnostics: `sample_miss_transfer_id`, `sample_false_alert_case_id`
- Warnings: `warnings`

---

## 4. Pydantic v2 Mirror Schema (for Pranay's FastAPI Route)

The `evaluation` package itself uses pure stdlib dataclasses so it runs offline anywhere. Pranay can paste the following Pydantic v2 mirror into `api/app/routes/evaluations.py` (no cross-import required):

```python
from typing import Any, Literal
from pydantic import AwareDatetime, BaseModel, ConfigDict

MethodName = Literal["sender_count", "rules", "model"]
MetricStatus = Literal["ok", "unavailable_empty_denominator"]
DatasetScope = Literal["custom_case_ranking", "ibm_transfer_coverage"]
SplitName = Literal["dev", "validation", "holdout", "synthetic_fixture"]
EvaluationStatus = Literal["complete", "incomplete", "blocked"]
MethodAcceptanceStatus = Literal[
    "complete",
    "incomplete_model_fallback",
    "incomplete_empty_denominator",
    "incomplete_blocked_dataset",
]

class MetricRatioResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    numerator: int
    denominator: int
    value: float | None
    status: MetricStatus
    note: str | None = None

class SampleDiagnosticResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["miss", "false_alert", "duplicate_review"]
    identifier: str
    reason: str
    details: dict[str, Any] = {}

class ReviewDecisionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    hour_utc: AwareDatetime
    rank: int
    case_id: str
    score: float
    first_alert_at: AwareDatetime
    outcome: Literal["new_credit", "duplicate_credit", "false_positive"]
    matched_ring_id: str | None = None
    jaccard_numerator: int | None = None
    jaccard_denominator: int | None = None
    matched_transfer_ids: list[str] = []

class CustomMethodResultResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    requested_method: MethodName
    actual_method: MethodName
    fallback_used: bool
    fallback_reason: str | None = None
    model_available: bool | None = None
    model_version: str | None = None
    feature_version: str | None = None
    acceptance_status: MethodAcceptanceStatus
    runtime_ms: float
    candidate_count: int
    selected_reviews: int
    reviews_with_new_credit: int
    duplicate_review_hits: int
    false_positive_reviews: int
    distinct_credited_rings: int
    planted_rings_total: int
    missed_planted_rings: int
    ring_recall: MetricRatioResponse
    review_precision: MetricRatioResponse
    duplicate_rate: MetricRatioResponse
    false_positive_rate: MetricRatioResponse
    legitimate_hours_flagged: MetricRatioResponse
    legitimate_control_pass_rate: MetricRatioResponse
    merchant_controls_flagged: MetricRatioResponse
    merchant_control_pass_rate: MetricRatioResponse
    unbudgeted_legitimate_hour_candidates: int
    credited_ring_ids: list[str]
    missed_ring_ids: list[str]
    flagged_legitimate_hours: list[str]
    sample_miss: SampleDiagnosticResponse | None = None
    sample_false_alert: SampleDiagnosticResponse | None = None
    sample_duplicate_review: SampleDiagnosticResponse | None = None
    decisions: list[ReviewDecisionResponse] = []
    warnings: list[str] = []

class IbmMethodResultResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    requested_method: MethodName
    actual_method: MethodName
    fallback_used: bool
    fallback_reason: str | None = None
    model_available: bool | None = None
    model_version: str | None = None
    feature_version: str | None = None
    acceptance_status: MethodAcceptanceStatus
    runtime_ms: float
    candidate_count: int
    selected_reviews: int
    distinct_labeled_transfers_hit: int
    in_window_labeled_transfers_total: int
    excluded_context_labeled_transfers_seen: int
    transfer_coverage: MetricRatioResponse
    reviews_with_labeled_evidence: MetricRatioResponse
    sample_miss_transfer_id: str | None = None
    sample_false_alert_case_id: str | None = None
    warnings: list[str] = []

class EvaluationReportResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal["evaluation-v1"]
    evaluation_id: str
    run_id: str
    dataset_scope: DatasetScope
    split: SplitName
    is_synthetic: bool
    source: str
    generated_at: AwareDatetime
    as_of: AwareDatetime
    window_start: AwareDatetime
    window_end: AwareDatetime
    context_start: AwareDatetime | None = None
    context_end: AwareDatetime | None = None
    window_extended: bool = False
    extension_days: int = 0
    extension_reason: str | None = None
    review_budget_per_hour: int
    budget_override_used: bool
    tie_break_rule: str
    candidate_pool_sha256: str
    candidate_count: int
    evaluated_hours_utc: list[str]
    source_metadata: dict[str, Any] = {}
    answer_key_sha256: str | None = None
    status: EvaluationStatus
    acceptance_notes: list[str] = []
    warnings: list[str] = []
    exclusions: list[str] = []
    limitations: list[str] = []
    methods: list[CustomMethodResultResponse] | list[IbmMethodResultResponse]
    total_runtime_ms: float
```

---

## 5. Offline Reproduction Commands

```powershell
# Custom AT-05 synthetic smoke fixture
python -m evaluation.cli --scope custom_case_ranking --synthetic-fixture

# IBM transfer-coverage synthetic smoke fixture
python -m evaluation.runner --scope ibm_transfer_coverage --synthetic-fixture

# Real / custom bundle (separate held-out answer key file)
python -m evaluation.cli --scope custom_case_ranking --candidates candidates.json --answer-key heldout_key.json --rankings frozen_rankings.json --output eval_report.json
```
