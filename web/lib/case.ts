import { formatOriginalAmount } from "./formatters";
import { DEFAULT_API_BASE as api } from "./extended-api";

export { api };
export const money = (paise?: number | null) =>
  typeof paise === "number" && Number.isFinite(paise)
    ? new Intl.NumberFormat("en-IN", {
        style: "currency",
        currency: "INR",
        minimumFractionDigits: 0,
        maximumFractionDigits: 2,
      }).format(paise / 100)
    : "N/A";
export function explain(text: string) {
  return text.replace(/\((\d+) paise\)/g, (_, amount) => "(" + money(+amount) + ")");
}
export const time = (iso: string) => new Date(iso).toISOString().slice(11, 16) + " UTC";
export function clock(iso: string) {
  const value = new Date(iso).toISOString().slice(11, 23);
  return value.endsWith(":00.000") ? value.slice(0, 5) : value.replace(/\.000$/, "");
}
export const day = (iso: string) =>
  new Date(iso).toLocaleDateString("en-GB", {
    day: "2-digit",
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  });

export type Run = {
  run_id: string;
  source?: string;
  source_name: string;
  window_start: string;
  window_end: string;
  status: string;
  counts: {
    received_rows?: number;
    valid_rows?: number;
    accepted_rows: number;
    duplicate_rows: number;
    rejected_rows?: number;
    persisted_rows?: number;
  };
  assumptions: string[];
  warnings: string[];
};
export type Summary = {
  case_id: string;
  rank: number;
  anchor_accounts: string[];
  score: number;
  first_alert_at: string;
  first_reasons: string[];
  later_reasons: string[];
};
export type Queue = {
  total: number;
  cases: Summary[];
  warnings: string[];
  method: string;
  requested_method: string;
};
export type Transfer = {
  transfer_id: string;
  sender_id: string;
  receiver_id: string;
  amount_paise?: number | null;
  currency?: string | null;
  paid_minor?: number | null;
  paid_currency?: string | null;
  paid_currency_scale?: number | null;
  received_minor?: number | null;
  received_currency?: string | null;
  received_currency_scale?: number | null;
  paid_raw?: string | null;
  received_raw?: string | null;
  source_row_id?: string | null;
  observed_at_assumed?: boolean;
  occurred_at: string;
  observed_at: string;
  available_at: string;
};
export type Snapshot = Summary & {
  run_id: string;
  source_name: string;
  as_of: string;
  method: string;
  requested_method: string;
  transfers: Transfer[];
  nodes: { id: string }[];
  model_version: string;
  file_sha256: string;
  evidence_ids: string[];
  later_evidence_ids: string[];
  later_evidence_visible_from: Record<string, string>;
  warnings: string[];
  assumptions: string[];
};
export type Review = { review_id: string; reason: string; decision: string; recorded_at: string };
export type Report = { case: Snapshot; review: Review | null; assumptions: string[] };
export type Scenario = {
  hold_at: string;
  disputed_paise: number;
  legitimate_paise: number;
  bounds_paise: number[];
  balances_paise: Record<string, number>;
  total_paise: number;
  history: {
    transfer_id: string;
    occurred_at: string;
    amount_paise: number;
    skipped_reason: string | null;
    balances_paise: Record<string, number>;
  }[];
};
export type Replay =
  | { available: false; reason: string }
  | {
      available: true;
      scenarios: [Scenario, Scenario];
      disputed_difference_paise: number;
      legitimate_difference_paise: number;
      assumptions: string[];
    };

export type SampleOption = {
  id: string;
  label: string;
  source: string;
  is_synthetic: boolean;
  available: boolean;
  description?: string;
};

export type CurrencyBucketTotal = {
  row_count: number;
  exact_decimal_sum: string;
};

export type SampleLoadResponse = {
  run_id: string;
  sample_id: string;
  is_synthetic: boolean;
  source: string;
  counts: {
    received_rows?: number;
    valid_rows?: number;
    accepted_rows: number;
    duplicate_rows: number;
    rejected_rows?: number;
    persisted_rows?: number;
  };
  warnings: string[];
  paid_by_currency: Record<string, CurrencyBucketTotal | string | number>;
  received_by_currency: Record<string, CurrencyBucketTotal | string | number>;
  cross_currency_rows: number;
  timestamp_assumption: string;
};

/**
 * Format a transfer amount in its ORIGINAL currency and scale without FX conversion.
 * Supports legacy INR `amount_paise` rows and IBM multi-currency/cross-currency rows.
 */
export function formatTransferAmount(t: Transfer): string {
  const paidCurrency = t.paid_currency ?? t.currency ?? (t.amount_paise != null ? "INR" : null);
  const paidMinor = t.paid_minor ?? t.amount_paise ?? null;
  const paidScale = t.paid_currency_scale ?? 2;
  const paidStr = formatOriginalAmount({
    minorUnits: paidMinor,
    rawDecimal: t.paid_raw,
    currency: paidCurrency,
    scale: paidScale,
  });

  const recvCurrency = t.received_currency ?? null;
  const recvMinor = t.received_minor ?? null;
  const recvScale = t.received_currency_scale ?? 2;
  const hasDistinctReceived =
    recvCurrency !== null &&
    (paidCurrency === null ||
      recvCurrency.trim().toUpperCase() !== paidCurrency.trim().toUpperCase() ||
      (recvMinor !== null && paidMinor !== null && recvMinor !== paidMinor) ||
      (Boolean(t.received_raw) && Boolean(t.paid_raw) && t.received_raw !== t.paid_raw));

  if (!hasDistinctReceived) return paidStr;
  const recvStr = formatOriginalAmount({
    minorUnits: recvMinor,
    rawDecimal: t.received_raw,
    currency: recvCurrency,
    scale: recvScale,
  });
  return `${paidStr} → ${recvStr}`;
}

export function message(err: unknown) {
  if (err instanceof TypeError) {
    return api ? "API unreachable. Check FastAPI at " + api + " and retry."
      : "The demo is temporarily unavailable. Please retry.";
  }
  return err instanceof Error ? err.message : "Unable to load data.";
}
export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(api + "/api/v1" + path, { cache: "no-store", ...init });
  const data = await response.json();
  if (!response.ok) {
    const issue = data.errors?.[0];
    const detail = Array.isArray(data.detail)
      ? data.detail.map((e: { msg: string }) => e.msg).join(" ")
      : data.detail;
    throw new Error(
      issue
        ? (issue.row ? "Row " + issue.row + " · " : "") + issue.message
        : detail || data.message || "Request failed (" + response.status + ")",
    );
  }
  return data as T;
}
export function post<T>(path: string, body: object, signal?: AbortSignal) {
  return request<T>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
}
export async function upload(file: File, signal?: AbortSignal) {
  if (file.size > 10 * 1024 * 1024) throw new Error("CSV exceeds the 10 MiB upload limit.");
  const body = new FormData();
  body.set("file", file);
  const run = await request<Run>("/runs", { method: "POST", body, signal });
  if (run.status !== "ready" || !run.window_end) throw new Error("No usable transfers in this file.");
  return run;
}

export async function fetchSamples(signal?: AbortSignal): Promise<SampleOption[]> {
  const data = await request<SampleOption[] | { samples: SampleOption[] }>("/samples", { signal });
  if (Array.isArray(data)) return data;
  if (data && Array.isArray(data.samples)) return data.samples;
  return [];
}

export function loadSampleById(sampleId: string, signal?: AbortSignal): Promise<SampleLoadResponse> {
  return request<SampleLoadResponse>("/samples/" + encodeURIComponent(sampleId) + "/load", {
    method: "POST",
    signal,
  });
}

export const casePath = (run: string, id?: string) =>
  "/runs/" + encodeURIComponent(run) + "/cases" + (id ? "/" + encodeURIComponent(id) : "");
export const query = (as_of: string, method: string) => new URLSearchParams({ as_of, method });
export const methodNames: Record<string, string> = {
  rules: "Relay rules",
  sender_count: "Sender count",
  model: "Trained model",
};
export const transferText = (t: Transfer) =>
  t.transfer_id +
  " · " +
  t.sender_id +
  " → " +
  t.receiver_id +
  " · " +
  formatTransferAmount(t) +
  " · " +
  time(t.occurred_at);
// Share in-flight synthetic uploads across Strict Mode mounts and tab switches.
const samples = new Map<string, Promise<Run>>();
export function sampleRun(name: string, csv: string) {
  const existing = samples.get(name);
  if (existing) return existing;
  const pending = upload(new File([csv], name, { type: "text/csv" })).catch((error) => {
    samples.delete(name);
    throw error;
  });
  samples.set(name, pending);
  return pending;
}
