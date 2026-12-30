# Pranay · Backend, replay and integration

[All handoffs and entry template](../STATUS.md) · [Acceptance tests](https://github.com/JVP008/FreezeFrame/blob/main/docs/SRS.md) · [Daily tasks](../WEEK.md)

- **Relevant checks** — AT-01, AT-03, AT-04, AT-06
- **Read updates from** — Charu and Jayesh
- **Pass results to** — Vedant and Anuja

**Starting point if there is no entry yet.** Check the fixed sample with python -m pytest -q tests/test_sample.py. Record which API requests work, where fresh uploads still fail and the next contract change.

## Session log

<!-- Pranay or their assistant adds the newest entry below this comment. Keep previous entries intact. -->

### 2026-12-30 03:05 UTC · Live explorer · Ready for integration review

- **Code** — [188e83e](https://github.com/JVP008/FreezeFrame/commit/188e83ea0944c628d1a48de03b8cdba1393facb0) on feature/pranay-live-investigation, based on main 2f30317 (merged #17). The live interface is at /explorer.
- **Changed** — Connected /explorer to the CSV, case, review, report and replay APIs. Added a time-filtered Cytoscape network and ledger, keyboard controls, a merchant comparison, a separate hold simulator and a print view for PDF. Updated the README, frontend dependencies, fonts and browser tests. Preserved the homepage showcase. Used Charu’s exact contracts/merchant.csv from c7a3800. The comparison adds one fictional seller payout in memory.
- **Checks** — 155 backend tests passed with one existing Starlette warning. npm audit, typecheck and production build passed. Eight Playwright tests passed twice against the local production build with Chrome. Initial tests caught an early tab switch being reset on sample load and an ambiguous error selector. Both were fixed. Checked 1360 px and 390 px layouts, dark theme and a one-page PDF at 09:10.
- **Scope** — Synthetic INR examples, first 100 ranked cases, fresh sample on reload. The simulator uses only dispute-v1. Trained model, IBM loading, full evaluation and second-laptop offline testing remain unverified.
- **Next** — Vedant and Jayesh should coordinate explorer and timeline edits before integrating. Anuja can repeat AT-03 and AT-04 on the preview, including rewind from 09:10 to 09:08 and the ₹7,200 edit. Charu should confirm the merchant control before the dataset branches are combined.

### 2026-12-29 18:12 UTC · Backend ready for integration on feature/pranay-ingestion

- **Tested code** — [e3a3a94](https://github.com/JVP008/FreezeFrame/commit/e3a3a9448be1384c9509ec0cf686948d2e843247) includes the dashboard from main at 21bed1c. Use the [API examples](https://github.com/JVP008/FreezeFrame/blob/e3a3a9448be1384c9509ec0cf686948d2e843247/contracts/api_examples.json) and the run instructions in that revision. Use fresh run and review IDs from your own requests.
- **Checked** — 155 backend tests passed with one TestClient deprecation warning. All 14 examples matched with the sample LF upload and generated IDs and timestamps normalized. Both 422 formats matched the OpenAPI document on all five affected routes. npm audit and pip-audit reported no known issues after updating python-multipart to 0.0.31. GitHub CI is tracked on the code PR.
- **Vedant** — The home page is a showcase. The current /explorer uses the demo route. Connect uploads and the case graph using the returned run ID. Check T06 at 09:08 UTC, the T07 return edge at 09:10 and rewind. Coordinate timeline ownership with Jayesh.
- **Jayesh** — CSV validation for #15 is in this branch. Check the existing behavior before implementing additional validation. Supply the detector callable from api/detection/ and the ranker from api/model/. Pranay owns the get_detector wiring. Agree on #14 with Vedant to avoid editing the same screen.
- **Charu and Anuja** — Try the merchant control for #8 and messy CSVs for #16. Verify identical rows count once and conflicting IDs, negative amounts and missing columns fail without changing a previous run. Record results and the tested commit in your own handoffs.
- **Still open** — IBM import, trained ranking, advanced graph analysis, evaluation and the live upload-to-export UI. The replay uses a separate fictional ledger. No bank actions occur.

### 2026-12-29 18:06 UTC · OpenAPI 422 union contract fix · Ready for publication review

- **Branch and starting commit** — `FreezeFrame-Integration` on `feature/pranay-ingestion` (base `4488612`), uncommitted local work only. No commits, pushes, merges, or PRs.
- **Goal** — Fix OpenAPI HTTP `422` schema mismatch on `GET cases`, `GET case detail`, `POST reviews`, `GET report`, and `POST replay` where business-rule errors return `{"detail": "..."}` while request-validation errors return `{"detail": [...]}`. Keep `/runs` `ErrorResponse` separate and unchanged.
- **Changed** —
  - `api/app/routes/schemas.py`: Added `DetailErrorResponse`, `ValidationErrorItem`, and `ValidationErrorResponse`.
  - `api/app/routes/investigations.py` & `api/app/routes/replay.py`: Declared `422: {"model": DetailErrorResponse | ValidationErrorResponse}` on all 5 affected endpoints without altering any runtime response bytes.
  - `docs/SRS.md`: Documented both `422` shapes (`{"detail": "..."}` and `{"detail": [...]}`) alongside `/api/v1/runs`'s separate `ErrorResponse` envelope.
  - `api/app/tests/test_investigations.py`: Added `test_422_openapi_union_and_runtime_bodies` asserting exact OpenAPI `anyOf` refs on all 5 endpoints, `ErrorResponse` ref on `/runs`, and validating live `422` responses of both shapes (including `sample_rules` on uploaded runs and reversed replay hold times) plus `POST /api/v1/runs`.
- **For Vedant** — Handle three error formats cleanly: (1) `/api/v1/runs` uses `ErrorResponse` (`code`, `message`, `errors`, ...); (2) investigation & replay business-rule errors (`404`/`409`/`422`/`500`/`502`) return `{"detail": "string"}`; (3) FastAPI query/body validation `422` errors return `{"detail": [{"loc": [...], "msg": "...", "type": "..."}]}`.
- **Checked** — Full suite `.venv\Scripts\python.exe -m pytest -v`: **155 passed, 1 warning in 42.44s** (only pre-existing Starlette `TestClient`/`httpx` deprecation warning). `contracts/api_examples.json` unchanged and still matches live endpoints (no runtime JSON changed).
- **Limitations** — Same pending teammate modules (`GET /api/v1/evaluations`, IBM import adapter, trained LightGBM/communities/>2-hop/propagation).
- **Next action** — Codex reviews the final diff for GitHub publication approval from Pranay. Notes file is local only (not pushed).

### 2026-12-29 18:04 UTC · Backend integration readiness & API contract verification · Ready for review

- **Branch and starting commit** — `FreezeFrame-Integration` on `feature/pranay-ingestion` (base `4488612`), uncommitted local work only. No commits, pushes, merges, or PRs.
- **Goal** — Audit all implemented endpoints against `docs/SRS.md`, verify the full 8-step investigation workflow + replay + injected detector plugin + CORS/OpenAPI, generate live `contracts/api_examples.json`, and prepare teammate integration instructions.
- **Changed** —
  - `contracts/api_examples.json` (new, 51,859 bytes): generated directly from live FastAPI `TestClient` responses covering `GET /health`, `GET /api/v1/runs/demo/cases/case-01`, `POST /api/v1/runs` (`202` + `422`), `GET /api/v1/runs/{run_id}`, `GET /api/v1/runs/{run_id}/cases` (`rules` + `model` fallback), `GET /api/v1/runs/{run_id}/cases/{case_id}` (`09:08Z` + `09:10Z`), `POST .../reviews` (`201`), `GET .../report` (`200` + `409` mismatch), and `POST /api/v1/replay` (reset `{}` + `720000` paise).
  - `api/app/main.py`: Added `expose_headers=["Content-Disposition"]` to `CORSMiddleware` so browsers can read report filenames cross-origin; added `HealthResponse` on `GET /health`.
  - `api/app/routes/investigations.py`: Added OpenAPI response/error schemas (`CaseListResponse`, `CaseDetailResponse`, `ReviewResponse`, `ReportResponse`, `DetailErrorResponse`) via `responses={...}` without changing runtime JSON bytes.
  - `api/app/routes/replay.py`: Added `ReplayResponse | ReplayUnavailableResponse` OpenAPI schemas via `responses={...}` without changing runtime JSON bytes.
  - `api/app/tests/test_investigations.py`: Added `test_openapi_schemas_and_cors_expose_content_disposition` verifying non-empty schemas for all 8 endpoints, CORS `Access-Control-Expose-Headers: Content-Disposition`, and `contracts/api_examples.json` keys.
- **SRS Endpoint Audit (honest status)** —
  - Implemented & tested: `GET /health`, `GET /api/v1/runs/demo/cases/case-01`, `POST /api/v1/runs` (custom CSV only), `GET /api/v1/runs/{run_id}`, `GET /api/v1/runs/{run_id}/cases`, `GET /api/v1/runs/{run_id}/cases/{case_id}`, `POST /api/v1/runs/{run_id}/cases/{case_id}/reviews`, `GET /api/v1/runs/{run_id}/cases/{case_id}/report`, `POST /api/v1/replay` (`dispute-v1` only).
  - **Not implemented yet**: `GET /api/v1/evaluations` (Anuja/Jayesh), IBM AMLworld adapter on `POST /api/v1/runs` (Charu `data_tools/`), trained LightGBM ranker / Louvain communities / >2-hop traversal / risk propagation (Jayesh `api/detection/` & `api/model/`).
  - Error-shape note (kept for compatibility): `/api/v1/runs` returns `ErrorResponse` (`code`, `message`, `errors`, ...); investigation/replay endpoints return FastAPI `{"detail": ...}`.
- **Integration instructions** —
  - **Vedant (`web/`)**: Use `contracts/api_examples.json` and `/openapi.json`. Upload multipart field `file` to `POST /api/v1/runs` (`10 MiB` cap; `413` on oversize, `422` with `run_id` + `counts` + `errors` on invalid CSV). Show `accepted_rows` (`== persisted_rows`, `0` on failed runs). Pass explicit UTC `as_of` across queue, detail, review, and report. Display `warnings` and `requested_method` vs `method` when `model` falls back to `rules`. Read `Content-Disposition` on `/report` downloads (now CORS-exposed). Render `later_evidence_ids` with `later_evidence_visible_from` separate from `evidence_ids`. Use `POST /api/v1/replay` (`{}` resets to `600000`). Handle both `ErrorResponse` (`/runs`) and `{"detail": ...}` (`/cases`, `/reviews`, `/report`, `/replay`).
  - **Jayesh (`api/detection/`, `api/model/`)**: Provide a callable in `api/detection/` for Pranay to connect through `get_detector()` in `api/app/detector_adapter.py`. Its signature is `fn(rows: Sequence[NormalizedTransfer], *, as_of: datetime, method: str) -> Detection`. Use only supplied visible `rows` (`available_at <= as_of`). Requirements enforced by API (`502` on violation): unique stable `case_id` per finding; finite `int | float` non-`bool` `score`; tz-aware `first_alert_at <= as_of`; non-empty `evidence_ids` all with `available_at <= first_alert_at`; non-overlapping `later_evidence_ids`; optional `later_evidence_visible_from` dict mapping subset of `later_evidence_ids` to tz-aware `datetime` satisfying `first_alert_at < visible_from <= as_of` and `transfer.available_at <= visible_from` (never `None` or string values). Set `method="rules"` and add a warning on model fallback.
  - **Charu (`data_tools/`)**: Map normalized records into `NormalizedTransfer` (`api/shared/models.py`): string IDs preserving leading zeros (`bank:account` for IBM), UTC `occurred_at`/`observed_at`/`available_at`, exact positive integer `paid_minor`/`received_minor`, independent `paid_currency_scale`/`received_currency_scale` (`None` when unclear — never invent scales or convert to INR), optional `paid_raw`/`received_raw`, and stable `source_row_id`. Exclude answer keys/labels from detector inputs; custom CSV rejects `observed_at < occurred_at`.
  - **Anuja (`evaluation/`, `tests/`, `docs/demo/`)**: Verify `AT-01`–`AT-04` against live API and `contracts/api_examples.json`: duplicate/conflict accounting, rewind removing future edges/reasons, `409` on mismatched review/cutoff/method/`requested_method`, `502` on invalid detector outputs (verified via `app.dependency_overrides[get_detector]`), `available=false` on invalid replay fixtures, and `dispute-v1` conservation (`₹12,000`). Keep `GET /api/v1/evaluations` marked pending until `evaluation/` and trained ranker land.
- **Checked** — Full suite `.venv\Scripts\python.exe -m pytest -v`: **154 passed, 1 warning in 34.79s** (only pre-existing Starlette `TestClient`/`httpx` deprecation warning). Live workflow verified via `TestClient`: upload (`202`+`422`), status (`200`), queue (`rules`+`model` fallback), case detail (`09:08Z`/`09:10Z`/rewind), review (`201`), report (`200`+`409` mismatch), replay (`{}`/`720000`), injected detector plugin (`get_detector`), OpenAPI non-empty schemas on all 8 endpoints, and CORS (`POST`, `413`, `Content-Disposition` exposed). No commits, pushes, or merges performed. Notes file is local only.

### 2026-12-29 17:52 UTC · Replay ledger validation & invariant hardening · Ready for review

- **Branch and starting commit** — `FreezeFrame-Integration` on `feature/pranay-ingestion` (base `4488612`), uncommitted local work only. No commits, pushes, merges, or PRs.
- **Goal** — Fix four Codex-reproduced `dispute-v1` ledger validation defects in `api/replay/engine.py` (`SIM-01`–`SIM-04`, `AT-04`), verify exact rational attribution, bounds, conservation, and independence with seeded randomized invariant tests.
- **Changed** —
  - `api/replay/engine.py` (`check_example`):
    1. Enforced exact `dispute-v1` opening balances (`{"A": 200000, "B": 0, "C": 0}`).
    2. Enforced `len(example.disputed_ids) == 4` and four distinct external payers (`len({r.sender_id for r in rows[:4]}) == 4`) outside `{"A", "B", "C", "X"}`.
    3. Enforced `paid_currency_scale == 2`, `received_currency_scale == 2`, and `paid_raw is None` / `received_raw is None` alongside fee-free `INR`.
    4. Added independent pre-edit validation of the original unheld ledger (non-negative balances, full funding, running conservation) so underfunded `T05` (`500000`) returns `available=false` even when both holds block `T06`.
    5. Enforced exact `dispute-v1` source payment amounts (`[250000, 250000, 250000, 250000, 900000, 600000, 100000, 500000]`) so tampered source `T06` (`999999` / `599999`) or deposits return `available=false` while preserving user-configurable `onward_amount_paise` in `[600000, 900000]`.
  - `api/app/tests/test_investigations.py`: Added 11 TDD tests (10 failed before fix, all 11 pass after): invalid opening balances, duplicate payer `P1`, underfunded `T05` with both holds blocking `T06`, tampered `T06`/`T01` amounts, unsupported currency scales / raw strings, and 40-case seeded (`Random(20261229)`) invariant test checking exact `Fraction` disputed attribution, bounds, step-by-step balance conservation (`200000 → 1200000`), non-negative balances, scenario independence, and untouched `contracts/transfers.csv`.
- **Checked** —
  - Pre-fix targeted pytest: **10 failed, 1 passed** (reproduced all 4 defects + currency-scale checks).
  - Post-fix full suite `.venv\Scripts\python.exe -m pytest -v`: **153 passed, 1 warning in 43.70s** (only pre-existing Starlette `TestClient`/`httpx` deprecation warning).
  - Verified exact B results in paise/rupees: early hold `900000 / 750000 / 150000`; late `600000`: `300000 / 250000 / 50000`; late `720000`: `180000 / 150000 / 30000`; late `900000`: `0 / 0 / 0`; total `1200000` conserved.
- **Limitations** — Hardened strictly for the closed `dispute-v1` fictional ledger; general multi-account replay remains intentionally out of scope.
- **Next action** — Codex reviews `api/replay/engine.py` and the 11 new tests before integration/publication approval. Notes file is local only (not pushed).

### 2026-12-29 17:48 UTC · Legacy review compatibility & detector validation · Ready for review

- **Branch and starting commit** — `FreezeFrame-Integration` on `feature/pranay-ingestion` (base `4488612`), uncommitted local work only. No commits, pushes, merges, or PRs.
- **Goal** — Fix two remaining issues after Codex's 136-test check: (1) backward compatibility in `matching_review()` for pre-`later_evidence_visible_from` review snapshots without weakening integrity, and (2) strict HTTP `502` validation for malformed `later_evidence_visible_from` provider outputs. Document `later_evidence_visible_from` in `docs/SRS.md`.
- **Changed** —
  - `api/storage/store.py`: Added `_parse_utc_iso()` and `_matches_legacy_snapshot()`. Legacy snapshots lacking `later_evidence_visible_from` match only when all other fields are identical and every `later_evidence_visible_from` timestamp is unambiguously inferred (`{}` for empty `later_evidence_ids`, or exact `transfer.available_at > first_alert_at` match for every non-empty entry). Any changed field, ambiguous relevance override, Bug 2 late-joined earlier transfer (`available_at <= first_alert_at`), or modified current snapshot returns `None` (`409`).
  - `api/app/routes/investigations.py`: Added `isinstance(raw_visible_from, dict)`, switched `raw_visible_from.get(key)` to explicit `key not in raw_visible_from` so `{"T07": None}` fails with `502` instead of silently falling back, and added `isinstance(vf, datetime)` before checking `tzinfo`/`utcoffset()`. Genuinely omitted keys (`{}`) remain supported.
  - `docs/SRS.md`: Documented `later_evidence_visible_from` UTC timestamps under `GET /runs/{run}/cases/{case}` in API agreements.
  - `api/app/tests/test_investigations.py`: Added 6 TDD regression tests covering malformed `later_evidence_visible_from` (`None`, string value, `None` value, list → `502`), omitted metadata (`{}` → `200`), and legacy/current review compatibility and tamper rejection (`200` on unambiguous `09:08Z`/`09:10Z`, `409` on altered score, cutoff, ambiguous override, Bug 2 late relevance, and altered current `later_evidence_visible_from`).
- **Checked** —
  - Pre-fix targeted pytest: **5 failed, 1 passed** (reproduced `None`, string, `None` value, list, and legacy `409`).
  - Post-fix full suite `.venv\Scripts\python.exe -m pytest -v`: **142 passed, 1 warning in 47.54s** (only pre-existing Starlette `TestClient`/`httpx` deprecation warning).
- **Limitations** — Legacy snapshots created from non-trivial joins where `visible_from != transfer.available_at` intentionally return `409` rather than guessing historical relevance.
- **Next action** — Codex reviews `api/storage/store.py`, `api/app/routes/investigations.py`, `docs/SRS.md`, and the 6 new tests before integration/publication approval. Notes file is local only (not pushed).

### 2026-12-29 17:43 UTC · DET-02 case identity & historical evidence immutability · Ready for review

- **Branch and starting commit** — `FreezeFrame-Integration` on `feature/pranay-ingestion` (base `4488612`), uncommitted local work only. No commits, pushes, merges, or PRs.
- **Goal** — Fix two Codex-reproduced DET-02 defects: (1) unstable case identity / `404` when a late-observed earlier `first` candidate triggered `relay_rules()`'s first-match `break` (Bug 1), and (2) historical `evidence_ids` mutating when a later trail brought in an earlier-available transfer like `T4` (Bug 2).
- **Changed** —
  - `api/app/detector_adapter.py`: Removed first-match `break` so all qualifying `(clock, first, second)` pairs within `SCAN_LIMIT = 200` and `budget = 200_000` are collected and sorted chronologically; earlier `(09:05, T3, T4)` always owns `case_id` and `first_alert_at` while later `(09:12, T2, T4)` attaches to the same group without discarding evidence. Added optional `Finding.later_evidence_visible_from: dict[str, datetime] = field(default_factory=dict)`. Enforced strict immutability: only originating/same-timestamp (`clock <= first_alert_at`) trails with `available_at <= first_alert_at` enter `evidence_ids`; any new payment contributed by a later trail (`clock > first_alert_at`) enters `later_evidence_ids` with `later_evidence_visible_from[tid] = max(clock, payment.available_at)`.
  - `api/app/routes/investigations.py`: Updated detector evidence validation to accept `later_evidence_visible_from` (enforcing exact key subset of `later_evidence_ids`, timezone-aware, `first_alert_at < visible_from <= as_of`, and `available_at <= visible_from`; plugins omitting it retain strict `available_at > first_alert_at` check). Exposed additive `later_evidence_visible_from` UTC map in case detail responses and reports.
  - `api/app/tests/test_investigations.py`: Added 7 TDD regression tests (all 7 failed before fix, all 7 pass after): `test_bug1_unstable_case_identity_preserves_earliest_alert` (rewind, reviews, reports at `09:10Z`/`09:12Z`), `test_bug2_historical_evidence_immutable_with_late_relevance` (rewind, reviews, reports, no `T4` in `evidence_ids`), and 5 parametrized `test_invalid_later_evidence_visible_from_rejected` cases (`502`).
  - Zero edits to `api/detection/`, `api/model/`, `web/`, `data_tools/`, `evaluation/`, or `tests/`.
- **Contract note (additive, backward-compatible)** — `Finding.later_evidence_visible_from` and case-detail JSON key `later_evidence_visible_from` map each `later_evidence_ids` entry to the UTC timestamp when it became relevant to the case (mirrors SRS `case_edges.visible_from`). Existing detectors omitting the field continue to work unchanged.
- **Checked** —
  - Pre-fix targeted pytest: **7 failed, 39 deselected** (Bug 1 reproduced ID change `relay-2a0f9b7be451c5229e0162ab` → `relay-49d3e15112b8e3b1df46b85b`).
  - Post-fix full suite `.venv\Scripts\python.exe -m pytest -v`: **136 passed, 1 warning in 37.66s** (only pre-existing Starlette `TestClient`/`httpx` deprecation warning).
- **Limitations** — Removing `break` inspects more `(second, first)` pairs on dense graphs, still hard-capped by `SCAN_LIMIT = 200` and `budget = 200_000` (sets `Partial coverage` warning on cap).
- **Next action** — Codex reviews `api/app/detector_adapter.py`, `api/app/routes/investigations.py`, the additive `later_evidence_visible_from` contract field, and the 7 new tests. Notes file is local only (not pushed).

### 2026-12-29 17:39 UTC · DET-02 grouping & case stability · Ready for review

- **Branch and starting commit** — `FreezeFrame-Integration` on `feature/pranay-ingestion` (base `4488612`), uncommitted local work only. No commits, pushes, merges, or PRs.
- **Goal** — Fix two Codex-reproduced `relay_rules()` defects to satisfy `DET-02`: (1) calendar-hour bucketing split related alerts across hour boundaries (`09:58Z` vs `10:02Z`), and (2) same-hour deduplication silently discarded additional evidence (`09:58Z` vs `09:59Z`).
- **Changed** —
  - `api/app/detector_adapter.py`: Replaced calendar-hour `used` set with `GROUP_WINDOW = timedelta(minutes=60)` anchored to each group's `first_alert_at` (inclusive `<= 60m`). Matches earliest overlapping group by shared core transfer (`{first.transfer_id, second.transfer_id}`), updates `group["core"]` for chained joins within the anchored 60m window, preserves original `case_id`, `first_alert_at`, `anchor_accounts`, `initial_ids`, and `initial_reasons`, appends new evidence/reasons without duplicates, partitions `<= first_alert_at` into `evidence_ids` and `> first_alert_at` into `later_evidence_ids` (sorted by `(occurred_at, transfer_id)`), and keeps `score` / `anchor_senders` deterministic. Preserves existing API contracts, `WINDOW = 15m`, `SCAN_LIMIT = 200`, and `budget = 200_000`.
  - `api/app/tests/test_investigations.py`: Added 6 TDD regression tests (all 6 failed before fix, all 6 pass after): cross-hour grouping + rewind (`09:58Z`/`10:02Z`), same-hour evidence accumulation + rewind (`09:58Z`/`09:59Z`), exact 60m boundary anchored to `first_alert_at` (`09:00Z`, `09:45Z`, `10:00:00Z` grouped; `10:00:01Z` separate), late-observed related trail (`10:02Z` obs `10:15Z`), unrelated separation + reversed input determinism, and same-timestamp grouping without duplicates.
  - Zero edits to `api/detection/`, `api/model/`, `web/`, `data_tools/`, `evaluation/`, or `tests/`.
- **Checked** —
  - Pre-fix targeted pytest: **6 failed, 33 deselected** (exact defects reproduced).
  - Post-fix full suite `.venv\Scripts\python.exe -m pytest -v`: **129 passed, 1 warning in 29.55s** (only pre-existing Starlette `TestClient`/`httpx` deprecation warning).
- **Limitations** — Bridge trail touching two existing groups attaches to the earliest group rather than merging (prevents case IDs vanishing on rewind). `relay_rules()` still uses `break` after the first qualifying `first` transfer per `second` to preserve search bounds. Grouping remains separate from hourly evaluation windows (`EV-02`). `first`+`second` reasons still use integer floor division (`//`).
- **Next action** — Codex reviews `api/app/detector_adapter.py` and the 6 new tests in `api/app/tests/test_investigations.py`. Notes file is local only (not pushed).

### 2026-12-28 18:53 UTC · Independent backend verification & defect fixes · Ready for review

- **Branch and starting commit** — `FreezeFrame-Integration` on `feature/pranay-ingestion` (base `4488612`), local uncommitted working tree only. No commits, pushes, merges, PRs, or branch switches.
- **Goal** — Independently verify Codex's integrated detection adapter, financial replay, freeze-time simulation, and investigation reports (`AT-02`, `AT-03`, `AT-04`), fix confirmed bugs strictly inside Pranay's owned folders (`api/app/`, `api/storage/`), and add regression tests.
- **Confirmed bugs fixed** —
  1. `api/app/routes/investigations.py`: Non-finite (`NaN`/`inf`/`-inf`) and `bool` detector scores were accepted (`200` with `score: null` or `True`), duplicate `case_id`s were not rejected, non-UTC `first_alert_at` offsets leaked straight into JSON/saved reviews, `DEMO` uppercase bypassed the reserved-fixture hint, and `StorageError` from `save_review`/`matching_review` wasn't sanitized to HTTP `500`. Fixed all five (returns `502` on invalid detector outputs, normalizes `first_alert_at` to UTC, aligns `RESERVED_RUN_IDS` casefold hint, sanitizes `StorageError`).
  2. `api/app/detector_adapter.py`: Self-transfers (`C -> C`) were falsely added to `later_evidence_ids` / `later_reasons` as forwarding; `later_evidence_ids` / `later_reasons` iterated in `available_at` order instead of economic `occurred_at` order; `_qualified()` used `second.occurred_at - WINDOW` instead of per-hop `hop.occurred_at - WINDOW`, missing inflows 13 min before the first hop. Fixed all three.
  3. `api/storage/store.py`: `save_review()` and `matching_review()` did not wrap `duckdb.Error` in `StorageError` or JSON corruption in `DataIntegrityError` like the rest of `DuckDBStore`. Fixed.
- **Changed** — `api/app/detector_adapter.py`, `api/app/routes/investigations.py`, `api/storage/store.py`, `api/app/tests/test_investigations.py` (+16 regression test cases). Zero edits to `web/`, `api/detection/`, `api/model/`, `data_tools/`, `evaluation/`, `tests/`, or `contracts/`.
- **Checked** —
  - `.venv\Scripts\python.exe -m pytest -v` → **123 passed, 1 warning in 32.76s** (up from 107; only pre-existing Starlette `TestClient`/`httpx` deprecation warning).
  - Adversarial probes verified: late credit qualification only at observation time (`09:11Z`), paise boundary rounding (`600001`, `600002`, `600003`, `600009`, `899999` with banker's rounding & exact ₹12,000 conservation), `+05:30` hold times, equal/naive/extra-field replay rejections, `demo` review restart persistence, `model` vs `rules` review mismatch (`409`), empty/cross-run `review_id` rejection (`409`), non-INR `Partial coverage` warning.
  - Replay (`api/replay/engine.py`, `api/app/routes/replay.py`) had **zero confirmed bugs** — exact `Fraction` math, bounds, conservation, and fixture isolation all held.
- **Limitations remaining** — Bounded two-stage INR fallback rules only (no Louvain communities, >2-hop chains, risk propagation, or trained LightGBM); calendar-hour core-transfer deduplication (`09:58Z` vs `10:02Z`); single-process `RLock` only; integer floor division (`//`) in reason percentages (`66%` for 2/3); `assumptions` retains `"defaulted observed_at ..."` wording even when a later duplicate upgrades provenance; replay applies only to `dispute-v1`.
- **Next action** — Codex reviews the four edited files (no remote publication yet). Vedant connects `cases`, `reviews`, `report`, and `replay` endpoints; Jayesh implements `Detector` returning finite numeric non-bool scores, unique `case_id`s, UTC `first_alert_at`, and strictly partitioned `evidence_ids`/`later_evidence_ids`. Notes file is local only (not pushed).

### 2026-12-28 18:25 UTC · Backend investigation and replay · Ready for review

- **Branch** — feature/pranay-ingestion, working tree based on 4488612. Changes remain local and uncommitted.
- **Goal** — Support AT-02, AT-03 and AT-04 backend checks alongside the existing custom CSV ingestion.
- **Changed** — Added a replaceable detector provider and bounded two-stage INR relay rules. Added case list and detail, saved analyst reviews and matching JSON exports. Added a separate B-only fictional replay with exact fractional attribution, bounds, skipped transfers and conservation checks. Updated README with API examples.
- **Checked** — Full Python suite 107 passed with one Starlette TestClient deprecation warning. Ruff checks passed for six affected Python files. A temporary Uvicorn server accepted the sample upload, returned T06 at 09:08, showed T07 only at 09:10, exported a matching review and rejected a mismatched cutoff. Default replay returned 500000 paise disputed difference and 100000 paise legitimate difference. Edited T06 to 720000 paise and verified the late estimate of 150000 paise. Server stopped.
- **Limits** — Fallback rules cover bounded INR relays. Model requests explicitly fall back to rules. Community detection, full multi-hop analysis, risk propagation, trained ranking, IBM imports, evaluation and browser integration remain pending. Replay applies only to the closed fictional ledger.
- **Next** — Jayesh can provide a reviewed detector through get_detector in api/app/detector_adapter.py. Vedant can connect the documented case, review, report and replay endpoints. Anuja can independently verify AT-02 through AT-04. Charu can validate the IBM mapping. Keep handoffs on team-workspace.
- **Publication** — No commits, pushes or merges made. Worker worktrees preserved.

### 2026-12-28 17:58 UTC · Day 2 · Integrated locally, ready for review

- **Branch** — FreezeFrame-Integration, feature/pranay-ingestion from 4488612. Uncommitted working tree. No remote publication. Worker checkouts left intact.
- **Scope** — AT-01 custom CSV portion, IN-01, IN-02, run isolation in IN-04, availability in IN-05. IBM import and full offline acceptance remain pending.
- **Changed** — Matched five shared source files in all four worktrees. Integrated storage, ingestion and routes. Fixed concurrent demo reads, CORS POST, bounded request body before multipart parsing, consistent input errors, duplicate provenance and availability checks. See README for a PowerShell request.
- **Checked** — .venv/Scripts/python -m pytest -q reported 90 passes including 12 integrated tests under api/app/tests. One Starlette TestClient deprecation warning. pip check passed. Real local Uvicorn on a disposable DB returned 202 for eight payments, 200 for matching status and 413 on oversized chunked input. Fixed sample remained six payments. Server stopped.
- **Decisions** — Equivalent observations deduplicate with explicit provenance preferred. Different observation times conflict. New transfer tables enforce available_at = greatest(occurred_at, observed_at). Custom CSV rejects observations before occurrence. No assumption about IBM chronology. window_end uses latest availability.
- **Next** — Vedant uses file on POST /api/v1/runs and GET /api/v1/runs/{run_id}. Display accepted_rows = persisted_rows, zero on failed batches. Charu maps paid_currency_scale and received_currency_scale independently, preserves paid_raw, received_raw and source_row_id, and confirms IBM time basis. Jayesh uses get_transfers(run_id, as_of=aware_cutoff). Anuja verifies AT-01 independently with IBM once ready.
- **Pending** — Separate authorization for Git publication. No UI upload, live detector or browser suite verified in this session.

### 2026-12-28 17:52 UTC · Day 2 (Ingestion foundation) · Ready for review (unintegrated)

- **Branch and starting commit** — Base `4488612` across all four code worktrees, uncommitted work only (no commits/pushes/merges): `FreezeFrame-Integration` (`feature/pranay-ingestion`), `FreezeFrame-Storage` (`pranay/storage`), `FreezeFrame-CSV` (`pranay/csv`), `FreezeFrame-API` (`pranay/api`). Shared venv created at `FreezeFrame-Integration/.venv` (Python 3.13.14) with pinned `api/requirements.txt` + `python-multipart==0.0.24`.
- **Goal** — Transaction ingestion foundation (`IN-01`, `IN-02`, `IN-04`, relevant `IN-05`, `NFR-01`–`NFR-04`) and IBM-ready storage contracts (`IN-03` schema prep without Charu's adapter). Supports `AT-01` and `AT-06`.
- **Changed (implemented, NOT yet integrated into `FreezeFrame-Integration/api/app/main.py`)** —
  - Canonical read-only contract `api/shared/` (`__init__.py`, `constants.py`, `errors.py`, `models.py`, `protocols.py`) created in `FreezeFrame-Integration` and copied byte-identically (SHA-256 verified) to `FreezeFrame-Storage`, `FreezeFrame-CSV`, and `FreezeFrame-API`. Also added `python-multipart==0.0.24` to `FreezeFrame-Integration/api/requirements.txt`.
  - `FreezeFrame-Storage` (`api/storage/`): `schema.py`, `store.py` (`DuckDBStore` implementing `RunStoreProtocol` with `RLock`, `read_only=False` + `SET TimeZone='UTC'`, atomic `BEGIN`/`COMMIT`/`ROLLBACK`, chunked parameterized multi-row inserts, independent nullable IBM currency scales), `__init__.py`, `tests/test_store.py`.
  - `FreezeFrame-CSV` (`api/app/ingestion/`): `parser.py` (`parse_custom_csv`, `sanitize_filename`, `parse_amount_paise`, `normalize_utc_timestamp`), `__init__.py`, `tests/test_parser.py`. Enforces 10 MiB limit, UTF-8/BOM, duplicate header rejection, extra-column ignoring with warning, leading-zero string IDs, strict positive integer paise (`INR` only), UTC timestamps, `observed_at < occurred_at` rejection, identical duplicate collapse, conflicting `transfer_id` rejection, error capping (`100` shown with exact `total_error_count`), and exact row accounting (`received_rows == valid_rows + duplicate_rows + rejected_rows`).
  - `FreezeFrame-API` (`api/app/routes/`): `schemas.py`, `dependencies.py`, `runs.py` (`POST /api/v1/runs`, `GET /api/v1/runs/{run_id}`), `__init__.py`, `tests/test_runs.py`. Returns `202` (`ready`), `422` (`failed` metadata only, `persisted_rows == accepted_rows == 0`), `409` (`RunAlreadyExistsError`), `413` (`payload_too_large`), `404` (unknown / reserved `demo` with fixture hint), and sanitized `500`.
- **Checked** —
  - `FreezeFrame-Storage`: `pytest -v -s api/storage/tests/test_store.py` → **14 passed in 7.30s**. Measured DuckDB insert/read: 1,000 rows `insert=0.3178s`, `read_all=0.0544s`, `read_as_of=0.0424s`; 10,000 rows `insert=2.3161s`, `read_all=0.2735s`, `read_as_of=0.1354s`.
  - `FreezeFrame-CSV`: `pytest -v -s api/app/ingestion/tests/test_parser.py` → **35 passed in 1.22s**. Measured parsing: 1,000 rows `12.59 ms`; 10,000 rows `116.02 ms`.
  - `FreezeFrame-API`: `pytest -v api/app/routes/tests/test_runs.py` → **26 passed, 1 warning in 1.73s** (after applying verifier fixes F3 and F5).
  - `FreezeFrame-Integration`: `pytest -q tests/test_sample.py` → **3 passed, 1 warning in 1.09s**.
  - Independent read-only verifier dry run wired real `parse_custom_csv` + `DuckDBStore` + `runs.router` in memory: all 7 E2E scenarios passed (valid 8 rows, duplicate collapse 9→8, conflict rollback 2→0 persisted, leading zeros + ignored `label`, late obs hidden at 09:08Z / visible at 09:11Z, two isolated `T06` runs, exact 10 MiB=202 / +1 byte=413).
  - Untested / pending: full live integration into `api/app/main.py`, browser multipart upload with `web/`, live detection (`api/detection/`), replay (`api/replay/`), reviews/report, IBM adapter (`data_tools/`), and offline second-laptop check.
- **Blocked** — None for module code; integration awaits Codex cross-worktree review & approval.
  - **Open integration findings (in `FreezeFrame-Integration/api/app/main.py`)**:
    - **F1 [HIGH]**: `health()` and `case()` use `read_only=True` while `lifespan()`, `tests/test_sample.py`, and `DuckDBStore` use `read_only=False` (reproduced DuckDB 2.0.1 `ConnectionException`). Switch to `read_only=False` during integration.
    - **F2 [MEDIUM]**: `CORSMiddleware` only allows `GET` (needs `"POST"`). Also add ASGI middleware rejecting raw `POST /api/v1/runs` bodies `> MAX_REQUEST_BODY_BYTES` before Starlette multipart parsing.
    - **Low/Info items**: Confirm with Pranay/Charu whether blank vs explicit `observed_at == occurred_at` should remain a conflict (F4) and whether IBM data can ever have `observed_at < occurred_at` before adding DB CHECK constraints (F6).
- **Next action** — Codex reviews all three worktrees (`pranay/storage`, `pranay/csv`, `pranay/api`), integrates into `FreezeFrame-Integration` (fixing F1 and F2 in `api/app/main.py`), and coordinates `AT-01` acceptance testing with Anuja and upload-UI schema handoff (`accepted_rows == persisted_rows`) with Vedant. Notes file is local only (not pushed).

### 2026-12-28 17:04 UTC · Team setup · Ready for review

- **Branch and starting commit** — docs/product-requirements from b8dbe54. Code documentation tested at b82d911.
- **Goal** — Separate the team records from the application's requirements and setup. No change to the product acceptance criteria.
- **Changed** — Handoffs and planning live here on team-workspace. The code checkout retains README.md, RULES.md, AGENTS.md, docs/PRD.md and docs/SRS.md. Use the README prompt for assistants that need explicit instructions.
- **Checked** — In a fresh local clone, fetched team-workspace, added the sibling checkout, read all five logs with git show and edited a disposable copy of this log. Only the notes checkout changed. Checked both sets of links and ran python -m pytest -q tests/test_sample.py with three passes.
- **Blocked** — None for local setup. The cleanup needs the normal main branch review.
- **Next action** — Each owner reads STATUS.md here and uses the notes checkout for their next entry. Include the code commit tested.

### 2026-12-28 16:47 UTC · Team setup · Ready for review

- **Branch and starting commit** — docs/product-requirements from eb18a96 for this change.
- **Goal** — Prepare individual handoffs for AT-01 through AT-06. These entries track progress toward acceptance.
- **Changed** — Added the five logs, linked them from docs/STATUS.md, updated all five starter prompts and added a pull request checklist.
- **Checked** — Verified each name in the index and both read and write paths in the matching prompt, plus four agent instruction files. Ran python -m pytest -q tests/test_sample.py with three passes and a test client deprecation warning. Fresh upload and replay remain unverified.
- **Blocked** — No blocker for the documentation. Other assistants still need the branch containing these files.
- **Next action** — Pranay reviews the branch with the team. Each member opens their own log and records their first result. Vedant can check T06 against the fixed API response.
