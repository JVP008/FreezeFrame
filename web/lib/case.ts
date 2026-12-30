export const api = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000";
export const money = (paise: number) =>
  new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    minimumFractionDigits: 0,
    maximumFractionDigits: 2,
  }).format(paise / 100);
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
  source_name: string;
  window_start: string;
  window_end: string;
  status: string;
  counts: { accepted_rows: number; duplicate_rows: number };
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
  amount_paise: number;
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

export function message(err: unknown) {
  if (err instanceof TypeError) return "API unreachable. Check FastAPI at " + api + " and retry.";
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
export async function upload(file: File) {
  if (file.size > 10 * 1024 * 1024) throw new Error("CSV exceeds the 10 MiB upload limit.");
  const body = new FormData();
  body.set("file", file);
  const run = await request<Run>("/runs", { method: "POST", body });
  if (run.status !== "ready" || !run.window_end) throw new Error("No usable transfers in this file.");
  return run;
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
  money(t.amount_paise) +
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
