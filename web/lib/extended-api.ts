/**
 * Typed contracts and honest API fetchers for existing and planned FreezeFrame endpoints.
 *
 * Design rule:
 * - Every endpoint that is not yet wired on the backend returns
 *   `{ status: "unavailable", reason, endpoint, statusCode }` instead of
 *   fabricating sample metrics or mock live rows.
 * - Matches actual origin/main routes from `contracts/api_examples.json` while
 *   providing clean forward-compatible types for graph/ML/IBM/evaluation sprints.
 */

export const hostedDemo = process.env.NEXT_PUBLIC_HOSTED_DEMO === "1";
export const DEFAULT_API_BASE = hostedDemo
  ? ""
  : process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000";

/** Discriminated union preventing silent fallback to fabricated data. */
export type ApiAvailabilityResult<T> =
  | { status: "ready"; data: T }
  | { status: "unavailable"; reason: string; endpoint: string; statusCode?: number }
  | { status: "error"; message: string; endpoint: string; statusCode?: number };

export type RankingMethodId = "sender_count" | "rules" | "model";

export const RANKING_METHOD_LABELS: Record<RankingMethodId | string, string> = {
  sender_count: "Sender count",
  rules: "Graph rules (relay)",
  model: "Trained model (LightGBM)",
};

export type DatasetSourceId =
  | "custom_csv"
  | "sample_relay"
  | "merchant_check"
  | "ibm_hi_small";

export type DatasetSourceOption = {
  id: DatasetSourceId;
  label: string;
  description: string;
  /** Whether a live backend ingestion path exists right now. */
  available: boolean;
  /** Honest reason shown when `available` is false. */
  unavailableReason?: string;
  /** Whether the source uses synthetic/fictional data. */
  isSynthetic: boolean;
};

/** Default dataset sources reflecting verified backend capabilities. */
export const DEFAULT_DATASET_SOURCES: DatasetSourceOption[] = [
  {
    id: "sample_relay",
    label: "Sample relay",
    description: "Built-in fictional 8-transfer INR relay fixture (contracts/transfers.csv).",
    available: true,
    isSynthetic: true,
  },
  {
    id: "custom_csv",
    label: "Custom CSV upload",
    description: "Upload a validated UTF-8 CSV (up to 10 MiB, explicit UTC offsets, integer paise).",
    available: true,
    isSynthetic: false,
  },
  {
    id: "merchant_check",
    label: "Merchant check",
    description: "Side-by-side relay vs legitimate merchant settlement control (contracts/merchant.csv).",
    available: true,
    isSynthetic: true,
  },
  {
    id: "ibm_hi_small",
    label: "IBM HI-Small adapter",
    description: "Local batched AMLworld HI-Small window preserving bank+account and original currencies.",
    available: false,
    unavailableReason:
      "Backend ingestion endpoint for IBM HI-Small is not yet wired on /api/v1/runs. Adapter development is separate.",
    isSynthetic: false,
  },
];

/** Multi-currency-safe transfer record matching `contracts/api_examples.json`. */
export type ExtendedTransfer = {
  transfer_id: string;
  sender_id: string;
  receiver_id: string;
  occurred_at: string;
  observed_at: string;
  available_at?: string;
  observed_at_assumed?: boolean;
  /** Legacy INR paise field (may be omitted for non-INR transfers). */
  amount_paise?: number | null;
  currency?: string | null;
  /** Multi-currency fields emitted by origin/main ingestion-v1 API. */
  paid_minor?: number | null;
  paid_currency?: string | null;
  paid_currency_scale?: number | null;
  received_minor?: number | null;
  received_currency?: string | null;
  received_currency_scale?: number | null;
  paid_raw?: string | null;
  received_raw?: string | null;
  source_row_id?: string | null;
};

/** Feature or rule contribution surfaced in DetectionExplanationPanel. */
export type FeatureContribution = {
  feature: string;
  label: string;
  /** Raw feature value (number, string, or null if unavailable). */
  value: number | string | null;
  /** Additive contribution or rule weight; null when the method cannot provide one. */
  contribution: number | null;
  /** Explicitly separates heuristic/model signal from fraud probability. */
  kind: "rule" | "model_feature" | "baseline";
  direction?: "increases_priority" | "decreases_priority" | "neutral";
  note?: string;
};

/** Ranking metadata returned by `/api/v1/runs/{run_id}/cases` (plus optional ML sprint fields). */
export type RankingStatusInfo = {
  requested_method: RankingMethodId | string;
  actual_method: RankingMethodId | string;
  model_available: boolean;
  model_version?: string | null;
  fallback_used: boolean;
  fallback_reason?: string | null;
  warnings: string[];
};

/** Community membership record (planned graph-intelligence contract, GR-02 & GR-06). */
export type CommunityMember = {
  account_id: string;
  community_id: string;
  /** Proximity score in [0, 1] from shortest valid ordered hop (0.5^hops). NOT a fraud probability. */
  proximity_score?: number | null;
  hop_distance?: number | null;
  role?: "anchor" | "neighbor" | "merchant_context" | "member" | string;
  merchant_context_note?: string | null;
};

export type CommunitySnapshot = {
  algorithm: string;
  seed?: number | null;
  modularity?: number | null;
  cutoff_as_of: string;
  members: CommunityMember[];
  /** Shared disclaimer clarifying proximity != fraud probability. */
  disclaimer?: string;
  /** Optional additive Phase 4 search-bound truncation metadata. */
  truncation?: SearchTruncationInfo;
  /** Optional additive Phase 4 ordered multi-hop trace from primary anchor. */
  trace?: MultiHopTraceResult;
  /** Optional additive Phase 4 warnings from graph community/trace execution. */
  warnings?: string[];
};

/** One hop inside an ordered multi-hop transfer trace (GR-05). */
export type MultiHopStep = {
  hop_index: number;
  transfer: ExtendedTransfer;
  /** Whether this hop arrived after the initial alert cutoff. */
  is_later_evidence?: boolean;
  visible_from?: string | null;
};

/** Explicit search-bound truncation metadata required by GR-05 & NFR-02. */
export type SearchTruncationInfo = {
  truncated: boolean;
  truncation_reason?: string | null;
  inspected_transfers: number;
  max_transfers: number;
  max_hops: number;
};

export type MultiHopTraceResult = {
  start_account: string;
  as_of: string;
  steps: MultiHopStep[];
  truncation: SearchTruncationInfo;
};

/** Dataset scopes enforced by EV-03 and EV-04 — never merge into one metric. */
export type EvaluationDatasetScope = "custom_case_ranking" | "ibm_transfer_coverage";

export type EvaluationMethodRow = {
  requested_method: RankingMethodId | string;
  actual_method: RankingMethodId | string;
  model_version?: string | null;
  fallback_used: boolean;
  fallback_reason?: string | null;
  /** Number of reviews selected under fixed hourly cap. */
  reviews_selected: number;
  /** Budget cap enforced per UTC hour (default 5 per EV-02). */
  budget_per_hour: number;
  /** Unique planted networks credited (custom scope) — max 1 credit per ring. */
  unique_networks_credited?: number | null;
  planted_networks_total?: number | null;
  /** Duplicate reviews that hit an already-credited network (count against budget). */
  duplicate_reviews?: number | null;
  /** Precision numerator & denominator; denominator 0 renders as N/A. */
  precision_numerator?: number | null;
  precision_denominator?: number | null;
  /** IBM transfer coverage numerator & denominator (ibm scope only). */
  ibm_labeled_transfers_covered?: number | null;
  ibm_labeled_transfers_total?: number | null;
  /** Merchant control outcomes: hours flagged vs total legitimate hours. */
  merchant_control_flagged?: number | null;
  merchant_control_total?: number | null;
  /** Monotonic runtime in milliseconds. */
  runtime_ms?: number | null;
  notes?: string[];
};

/**
 * Proposed response payload for `GET /api/v1/evaluations` (not yet implemented
 * on origin/main backend). Kept strictly scoped and honest.
 */
export type EvaluationReport = {
  evaluation_id: string;
  schema_version: string;
  generated_at_utc?: string | null;
  dataset_scope: EvaluationDatasetScope;
  source_label: string;
  split?: string | null;
  status?: "complete" | "incomplete" | "blocked" | string | null;
  is_synthetic: boolean;
  window_start?: string | null;
  window_end?: string | null;
  budget_per_hour: number;
  tie_break_rule?: string | null;
  exclusions?: string[];
  limitations?: string[];
  methods: EvaluationMethodRow[];
};

/**
 * Derive honest RankingStatusInfo from an existing `/cases` or `/cases/{id}` response,
 * even before the backend adds explicit `model_available` / `fallback_used` booleans.
 */
export function deriveRankingStatus(payload: {
  requested_method: string;
  method: string;
  model_version?: string | null;
  warnings?: string[];
  model_available?: boolean;
  fallback_used?: boolean;
  fallback_reason?: string | null;
}): RankingStatusInfo {
  const warnings = payload.warnings ?? [];
  const inferredFallback =
    typeof payload.fallback_used === "boolean"
      ? payload.fallback_used
      : payload.requested_method !== payload.method;
  const fallbackWarning = warnings.find((w) => /unavailable|fallback|ranked using/i.test(w));
  const modelAvailable =
    typeof payload.model_available === "boolean"
      ? payload.model_available
      : payload.requested_method === "model"
        ? !inferredFallback
        : false;
  return {
    requested_method: payload.requested_method,
    actual_method: payload.method,
    model_available: modelAvailable,
    model_version: payload.model_version ?? null,
    fallback_used: inferredFallback,
    fallback_reason:
      payload.fallback_reason ??
      (inferredFallback ? fallbackWarning ?? "Requested method is unavailable; fell back to active ranker." : null),
    warnings,
  };
}

function extractErrorMessage(body: unknown, statusCode: number): string {
  if (body && typeof body === "object") {
    const rec = body as Record<string, unknown>;
    if (Array.isArray(rec.errors) && rec.errors.length > 0) {
      const first = rec.errors[0] as Record<string, unknown>;
      if (first && typeof first.message === "string") {
        const prefix = typeof first.row === "number" ? `Row ${first.row} · ` : "";
        return prefix + first.message;
      }
    }
    if (typeof rec.detail === "string") return rec.detail;
    if (Array.isArray(rec.detail) && rec.detail.length > 0) {
      return rec.detail
        .map((item) =>
          item && typeof item === "object" && typeof (item as Record<string, unknown>).msg === "string"
            ? (item as Record<string, string>).msg
            : "",
        )
        .filter(Boolean)
        .join(" ");
    }
    if (typeof rec.message === "string") return rec.message;
  }
  return `Request failed (${statusCode}).`;
}

/**
 * Fetch a planned or live endpoint and return an explicit `ApiAvailabilityResult<T>`.
 * HTTP 404 / 405 / 501 are classified as `"unavailable"` so UI components can display
 * an honest endpoint-unavailable state instead of generic crashes or mock data.
 */
export async function fetchWithAvailability<T>(
  path: string,
  options: { baseUrl?: string; signal?: AbortSignal; unavailableHint?: string } = {},
): Promise<ApiAvailabilityResult<T>> {
  const baseUrl = options.baseUrl ?? DEFAULT_API_BASE;
  const endpoint = `/api/v1${path.startsWith("/") ? path : `/${path}`}`;
  try {
    const response = await fetch(`${baseUrl}${endpoint}`, {
      cache: "no-store",
      signal: options.signal,
    });
    let payload: unknown = null;
    try {
      payload = await response.json();
    } catch {
      payload = null;
    }
    if (response.status === 404 || response.status === 405 || response.status === 501) {
      return {
        status: "unavailable",
        endpoint,
        statusCode: response.status,
        reason:
          options.unavailableHint ||
          extractErrorMessage(payload, response.status) ||
          "This endpoint is not yet available on the running API.",
      };
    }
    if (!response.ok) {
      return {
        status: "error",
        endpoint,
        statusCode: response.status,
        message: extractErrorMessage(payload, response.status),
      };
    }
    return { status: "ready", data: payload as T };
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw err;
    }
    const msg =
      err instanceof TypeError
        ? (baseUrl ? `API unreachable at ${baseUrl}. Start FastAPI locally and retry.` : "The demo is temporarily unavailable. Please retry.")
        : err instanceof Error
          ? err.message
          : "Unexpected request error.";
    return { status: "error", endpoint, message: msg };
  }
}

/** Exact `evaluation-v1` ratio shape from `evaluation/EVALUATION_CONTRACT.md` (#16). */
export type EvaluationV1MetricRatio = {
  numerator: number;
  denominator: number;
  value: number | null;
  status: "ok" | "unavailable_empty_denominator" | string;
  note?: string | null;
};

export type EvaluationV1CustomMethod = {
  requested_method: RankingMethodId | string;
  actual_method: RankingMethodId | string;
  fallback_used: boolean;
  fallback_reason?: string | null;
  model_version?: string | null;
  runtime_ms?: number | null;
  selected_reviews: number;
  reviews_with_new_credit?: number | null;
  duplicate_review_hits?: number | null;
  distinct_credited_rings?: number | null;
  planted_rings_total?: number | null;
  ring_recall?: EvaluationV1MetricRatio | null;
  review_precision?: EvaluationV1MetricRatio | null;
  merchant_controls_flagged?: EvaluationV1MetricRatio | null;
  legitimate_hours_flagged?: EvaluationV1MetricRatio | null;
  warnings?: string[];
};

export type EvaluationV1IbmMethod = {
  requested_method: RankingMethodId | string;
  actual_method: RankingMethodId | string;
  fallback_used: boolean;
  fallback_reason?: string | null;
  model_version?: string | null;
  runtime_ms?: number | null;
  selected_reviews: number;
  distinct_labeled_transfers_hit?: number | null;
  in_window_labeled_transfers_total?: number | null;
  transfer_coverage?: EvaluationV1MetricRatio | null;
  warnings?: string[];
};

/** Exact `evaluation-v1` top-level response contract for `GET /api/v1/evaluations` (#16). */
export type EvaluationV1Response = {
  schema_version: string;
  evaluation_id: string;
  run_id?: string | null;
  dataset_scope: EvaluationDatasetScope;
  split?: string | null;
  is_synthetic: boolean;
  source: string;
  generated_at?: string | null;
  window_start?: string | null;
  window_end?: string | null;
  review_budget_per_hour: number;
  tie_break_rule?: string | null;
  status?: "complete" | "incomplete" | "blocked" | string;
  exclusions?: string[];
  limitations?: string[];
  methods: (EvaluationV1CustomMethod | EvaluationV1IbmMethod)[];
};

/**
 * Convert an `evaluation-v1` backend payload (#16) into the normalized
 * `EvaluationReport` prop consumed by `EvaluationComparisonTable`.
 */
export function mapEvaluationV1ToReport(payload: EvaluationV1Response): EvaluationReport {
  const isCustom = payload.dataset_scope === "custom_case_ranking";
  return {
    evaluation_id: payload.evaluation_id,
    schema_version: payload.schema_version,
    generated_at_utc: payload.generated_at ?? null,
    dataset_scope: payload.dataset_scope,
    source_label: payload.source,
    split: payload.split ?? null,
    status: payload.status ?? null,
    is_synthetic: payload.is_synthetic,
    window_start: payload.window_start ?? null,
    window_end: payload.window_end ?? null,
    budget_per_hour: payload.review_budget_per_hour,
    tie_break_rule: payload.tie_break_rule ?? null,
    exclusions: payload.exclusions ?? [],
    limitations: payload.limitations ?? [],
    methods: payload.methods.map((raw) => {
      if (isCustom) {
        const m = raw as EvaluationV1CustomMethod;
        const merchantRatio = m.merchant_controls_flagged ?? m.legitimate_hours_flagged ?? null;
        return {
          requested_method: m.requested_method,
          actual_method: m.actual_method,
          model_version: m.model_version ?? null,
          fallback_used: m.fallback_used,
          fallback_reason: m.fallback_reason ?? null,
          reviews_selected: m.selected_reviews,
          budget_per_hour: payload.review_budget_per_hour,
          unique_networks_credited: m.distinct_credited_rings ?? m.ring_recall?.numerator ?? null,
          planted_networks_total: m.planted_rings_total ?? m.ring_recall?.denominator ?? null,
          duplicate_reviews: m.duplicate_review_hits ?? null,
          precision_numerator: m.review_precision?.numerator ?? m.reviews_with_new_credit ?? null,
          precision_denominator: m.review_precision?.denominator ?? m.selected_reviews,
          merchant_control_flagged: merchantRatio?.numerator ?? null,
          merchant_control_total: merchantRatio?.denominator ?? null,
          runtime_ms: m.runtime_ms ?? null,
          notes: m.warnings ?? [],
        };
      }
      const m = raw as EvaluationV1IbmMethod;
      return {
        requested_method: m.requested_method,
        actual_method: m.actual_method,
        model_version: m.model_version ?? null,
        fallback_used: m.fallback_used,
        fallback_reason: m.fallback_reason ?? null,
        reviews_selected: m.selected_reviews,
        budget_per_hour: payload.review_budget_per_hour,
        ibm_labeled_transfers_covered:
          m.distinct_labeled_transfers_hit ?? m.transfer_coverage?.numerator ?? null,
        ibm_labeled_transfers_total:
          m.in_window_labeled_transfers_total ?? m.transfer_coverage?.denominator ?? null,
        runtime_ms: m.runtime_ms ?? null,
        notes: m.warnings ?? [],
      };
    }),
  };
}

/** Fetch evaluation comparison results from `GET /api/v1/evaluations`. */
export async function fetchEvaluations(options: {
  evaluationId?: string;
  datasetScope?: EvaluationDatasetScope;
  baseUrl?: string;
  signal?: AbortSignal;
} = {}): Promise<ApiAvailabilityResult<EvaluationReport>> {
  const params = new URLSearchParams();
  if (options.evaluationId) params.set("evaluation_id", options.evaluationId);
  if (options.datasetScope) params.set("dataset_scope", options.datasetScope);
  const qs = params.size ? `?${params}` : "";
  const res = await fetchWithAvailability<EvaluationV1Response | EvaluationReport>(
    `/evaluations${qs}`,
    {
      baseUrl: options.baseUrl,
      signal: options.signal,
      unavailableHint:
        "No evaluation report is available for this dataset.",
    },
  );
  if (res.status !== "ready") return res;
  const data = res.data;
  if (options.datasetScope && data.dataset_scope !== options.datasetScope) {
    return {
      status: "error",
      endpoint: "/api/v1/evaluations",
      message: "The report belongs to a different dataset. Its metrics are hidden.",
    };
  }
  if ("review_budget_per_hour" in data) {
    return { status: "ready", data: mapEvaluationV1ToReport(data) };
  }
  return { status: "ready", data };
}

/** Fetch optional community membership data (planned endpoint). */
export function fetchCaseCommunities(
  runId: string,
  caseId: string,
  asOf: string,
  options: { baseUrl?: string; signal?: AbortSignal } = {},
): Promise<ApiAvailabilityResult<CommunitySnapshot>> {
  const qs = new URLSearchParams({ as_of: asOf }).toString();
  return fetchWithAvailability<CommunitySnapshot>(
    `/runs/${encodeURIComponent(runId)}/cases/${encodeURIComponent(caseId)}/communities?${qs}`,
    {
      baseUrl: options.baseUrl,
      signal: options.signal,
      unavailableHint:
        "Community detection endpoint is not wired yet on the live API. Seeded Louvain membership will appear once connected.",
    },
  );
}

/** Fetch dataset sources from backend if exposed, otherwise return verified default list. */
export async function fetchDatasetSources(options: {
  baseUrl?: string;
  signal?: AbortSignal;
} = {}): Promise<ApiAvailabilityResult<DatasetSourceOption[]>> {
  const res = await fetchWithAvailability<{ sources: DatasetSourceOption[] }>("/sources", {
    baseUrl: options.baseUrl,
    signal: options.signal,
    unavailableHint: "Backend source registry (/api/v1/sources) is not yet available.",
  });
  if (res.status === "ready") {
    if (Array.isArray(res.data?.sources)) {
      return { status: "ready", data: res.data.sources };
    }
    return {
      status: "error",
      endpoint: "/api/v1/sources",
      message: "Malformed response from /api/v1/sources: expected a sources array.",
    };
  }
  return res;
}
