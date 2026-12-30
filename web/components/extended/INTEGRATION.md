# Extended Investigation Components — Integration Guide

These components live strictly under `web/components/extended/`, `web/lib/formatters.ts`,
and `web/lib/extended-api.ts` so the existing showcase (`/`), `/explorer`, and Vedant's
existing components (`Workspace.tsx`, `Investigation.tsx`, `Network.tsx`, `ReviewTools.tsx`,
`MerchantCheck.tsx`, `Simulator.tsx`) remain completely untouched until you wire them in.

## 1. Import the shared stylesheet (once)

In `web/app/explorer/page.tsx` (right after `import "./workspace.css";`):

```tsx
import "../../components/extended/extended.css";
```

The stylesheet reuses FreezeFrame's existing light/dark CSS custom properties
(`--bg`, `--paper`, `--wash`, `--line`, `--ink`, `--dim`, `--green`, `--mint`,
`--warning`, `--cream`) with safe fallbacks scoped to `.ffx`.

## 2. Minimal integration snippets

### A. `DatasetSourceSelector` inside `Workspace.tsx`

```tsx
import { useState } from "react";
import { DatasetSourceSelector } from "./extended";
import type { DatasetSourceId } from "../lib/extended-api";

// Inside Workspace():
const [sourceId, setSourceId] = useState<DatasetSourceId>("sample_relay");

<DatasetSourceSelector
  selectedId={sourceId}
  disabled={busy}
  onSelect={(next) => {
    setSourceId(next);
    if (next === "custom_csv") input.current?.click();
    if (next === "sample_relay") void load();
    if (next === "merchant_check") setTab(1);
    // "ibm_hi_small" stays disabled/unavailable until backend /api/v1/runs supports it.
  }}
/>
```

### B. `RankingStatusBanner` inside `Investigation.tsx`

```tsx
import { RankingStatusBanner } from "./extended";
import { deriveRankingStatus } from "../lib/extended-api";

// Inside Investigation() where `queue` / `data` is rendered:
{queue && (
  <RankingStatusBanner
    status={deriveRankingStatus({
      requested_method: queue.requested_method,
      method: queue.method,
      model_version: data?.model_version ?? null,
      warnings: queue.warnings,
    })}
  />
)}
```

### C. `DetectionExplanationPanel` inside `Investigation.tsx`

```tsx
import { DetectionExplanationPanel } from "./extended";
import { methodNames } from "../lib/case";

<DetectionExplanationPanel
  caseId={data.case_id}
  methodLabel={methodNames[data.method] || data.method}
  firstAlertAt={data.first_alert_at}
  firstReasons={data.first_reasons}
  laterReasons={data.later_reasons}
  evidenceIds={data.evidence_ids}
  laterEvidenceIds={data.later_evidence_ids}
  laterEvidenceVisibleFrom={data.later_evidence_visible_from}
  rankingScore={data.score}
  selectedTransferId={selected}
  onSelectTransfer={choose}
/>
```

When Jayesh's ML/graph endpoints return `contributions` or `proximityScore`,
pass them directly via `contributions={data.contributions}` and
`proximityScore={data.proximity_score}`.

### D. `CommunityPanel` (optional panel or tab)

```tsx
import { useEffect, useState } from "react";
import { CommunityPanel } from "./extended";
import {
  fetchCaseCommunities,
  type ApiAvailabilityResult,
  type CommunitySnapshot,
} from "../lib/extended-api";

const [community, setCommunity] = useState<
  ApiAvailabilityResult<CommunitySnapshot> | { status: "loading" }
>({ status: "loading" });

useEffect(() => {
  const ac = new AbortController();
  setCommunity({ status: "loading" });
  fetchCaseCommunities(run.run_id, data.case_id, iso, { signal: ac.signal })
    .then(setCommunity)
    .catch(() => {});
  return () => ac.abort();
}, [run.run_id, data.case_id, iso]);

<CommunityPanel result={community} />
```

On the current `origin/main` backend, `/communities` returns 404 and the panel
honestly displays an `unavailable` state without fabricated memberships.

### E. `MultiHopEvidence` (ordered path + truncation warning)

```tsx
import { MultiHopEvidence } from "./extended";
import type { MultiHopTraceResult } from "../lib/extended-api";

// Build from backend trace response (preserving GR-05 max 6 hops / 200 transfers):
<MultiHopEvidence
  trace={trace}
  selectedTransferId={selected}
  onSelectTransfer={choose}
/>
```

### F. `EvaluationComparisonTable` (optional Evaluation tab)

```tsx
import { useEffect, useState } from "react";
import { EvaluationComparisonTable } from "./extended";
import {
  fetchEvaluations,
  type ApiAvailabilityResult,
  type EvaluationReport,
} from "../lib/extended-api";

const [evaluation, setEvaluation] = useState<
  ApiAvailabilityResult<EvaluationReport> | { status: "loading" }
>({ status: "loading" });

useEffect(() => {
  const ac = new AbortController();
  setEvaluation({ status: "loading" });
  fetchEvaluations({ signal: ac.signal }).then(setEvaluation).catch(() => {});
  return () => ac.abort();
}, []);

<EvaluationComparisonTable result={evaluation} />
```

## 3. Data & contract honesty guarantees

- **No fabricated metrics**: Unavailable endpoints (`GET /api/v1/evaluations`,
  `/communities`, IBM HI-Small ingestion) render `AsyncStateView` with
  `state="unavailable"` instead of mock live numbers.
- **Explicit UTC**: `formatUtcClock`, `formatUtcDateTime`, and `formatUtcDay`
  reject offset-less timestamps instead of silently applying browser local time.
- **Original currency preserved**: `formatOriginalAmount` renders INR paise as
  `₹…` and non-INR currencies (USD/EUR/etc.) with their explicit ISO code and
  exact minor-unit/decimal digits — zero FX conversion.
- **Legacy `web/lib/case.ts` note**: existing `Transfer` in `web/lib/case.ts`
  requires `amount_paise: number`, which the backend omits for non-INR rows.
  When wiring multi-currency runs into `/explorer`, migrate `Transfer` consumers
  to `ExtendedTransfer` + `formatOriginalAmount` (zero changes were made to
  `web/lib/case.ts` in this isolated branch).
- **No NaN / zero-denominator masking**: `formatRatio` returns `"N/A"` when the
  denominator is `0`, `null`, `undefined`, or non-finite.
- **Proximity ≠ probability**: Both `DetectionExplanationPanel` and
  `CommunityPanel` display explicit disclaimers.
