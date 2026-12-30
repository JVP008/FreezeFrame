"use client";

import { AlertCircle, CheckCircle2, Inbox, Loader2, PlugZap } from "lucide-react";

export type AsyncStateKind = "loading" | "empty" | "error" | "unavailable";

export type AsyncStateViewProps = {
  state: AsyncStateKind;
  title?: string;
  message: string;
  /** Optional endpoint path shown for `unavailable` or `error` states. */
  endpoint?: string;
  /** Optional retry button callback for recoverable errors. */
  onRetry?: () => void;
  retryLabel?: string;
  /** Optional secondary note (e.g., assumption or next step). */
  note?: string;
  className?: string;
};

const DEFAULT_TITLES: Record<AsyncStateKind, string> = {
  loading: "Loading…",
  empty: "No records yet",
  error: "Request failed",
  unavailable: "Endpoint unavailable",
};

/**
 * Accessible async status view covering loading, empty, error, and honest
 * endpoint-unavailable states. Never displays placeholder/mock metrics.
 */
export function AsyncStateView({
  state,
  title,
  message,
  endpoint,
  onRetry,
  retryLabel = "Retry",
  note,
  className,
}: AsyncStateViewProps) {
  const role = state === "error" ? "alert" : "status";
  const ariaLive = state === "error" ? "assertive" : "polite";
  const toneClass =
    state === "error"
      ? "ffx-state ffx-state-error"
      : state === "unavailable"
        ? "ffx-state ffx-state-warning"
        : "ffx-state";

  const Icon =
    state === "loading"
      ? Loader2
      : state === "error"
        ? AlertCircle
        : state === "unavailable"
          ? PlugZap
          : Inbox;

  return (
    <div
      className={className ? `ffx ${toneClass} ${className}` : `ffx ${toneClass}`}
      role={role}
      aria-live={ariaLive}
      aria-busy={state === "loading" ? "true" : undefined}
      data-async-state={state}
    >
      <Icon
        size={18}
        aria-hidden="true"
        className={state === "loading" ? "ffx-spinner" : undefined}
      />
      <div className="ffx-state-body">
        <strong className="ffx-state-title">{title ?? DEFAULT_TITLES[state]}</strong>
        <p className="ffx-state-text">{message}</p>
        {endpoint && (
          <p className="ffx-state-text ffx-muted">
            Endpoint: <code>{endpoint}</code>
          </p>
        )}
        {note && <p className="ffx-state-text ffx-muted">{note}</p>}
      </div>
      {state === "error" && onRetry && (
        <button type="button" className="ffx-btn" onClick={onRetry}>
          <CheckCircle2 size={14} aria-hidden="true" />
          {retryLabel}
        </button>
      )}
    </div>
  );
}
