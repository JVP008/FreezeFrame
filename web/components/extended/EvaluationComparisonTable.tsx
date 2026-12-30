"use client";

import { BarChart3 } from "lucide-react";
import {
  RANKING_METHOD_LABELS,
  type ApiAvailabilityResult,
  type EvaluationDatasetScope,
  type EvaluationReport,
} from "../../lib/extended-api";
import {
  formatRatio,
  formatRuntimeMs,
  formatSafeNumber,
  formatUtcDateTime,
} from "../../lib/formatters";
import { AsyncStateView } from "./AsyncStateView";

export type EvaluationComparisonTableProps = {
  result: ApiAvailabilityResult<EvaluationReport> | { status: "loading" };
  onRetry?: () => void;
};

const SCOPE_LABELS: Record<EvaluationDatasetScope, string> = {
  custom_case_ranking: "Custom case ranking (EV-03)",
  ibm_transfer_coverage: "IBM transfer coverage (EV-04)",
};

/**
 * Fair side-by-side comparison table across Sender count, Graph rules, and
 * Trained model. Shows budget cap, dataset scope separation, duplicate reviews,
 * unique network coverage, empty denominators as "N/A", merchant control,
 * runtime ms, fallback indicator, and synthetic badge.
 * Never invents numbers when GET /api/v1/evaluations is unavailable.
 */
export function EvaluationComparisonTable({
  result,
  onRetry,
}: EvaluationComparisonTableProps) {
  if (result.status === "loading") {
    return (
      <section className="ffx ffx-card" aria-label="Evaluation comparison">
        <AsyncStateView
          state="loading"
          title="Loading evaluation report…"
          message="Fetching the comparison for this dataset."
        />
      </section>
    );
  }

  if (result.status === "unavailable") {
    return (
      <section className="ffx ffx-card" aria-label="Evaluation comparison">
        <AsyncStateView
          state="unavailable"
          title="Evaluation report unavailable"
          message={result.reason}
          endpoint={result.endpoint}
          note="Only reports matching the selected dataset are shown."
        />
      </section>
    );
  }

  if (result.status === "error") {
    return (
      <section className="ffx ffx-card" aria-label="Evaluation comparison">
        <AsyncStateView
          state="error"
          title="Unable to load evaluation report"
          message={result.message}
          endpoint={result.endpoint}
          onRetry={onRetry}
        />
      </section>
    );
  }

  const report = result.data;
  const isCustomScope = report.dataset_scope === "custom_case_ranking";

  return (
    <section className="ffx ffx-card" aria-label="Evaluation comparison">
      <div className="ffx-header">
        <div>
          <h2 className="ffx-title">
            <BarChart3 size={18} aria-hidden="true" />
            Evaluation comparison
          </h2>
          <p className="ffx-subtitle">
            {report.source_label} · {report.evaluation_id} · schema {report.schema_version}
            {report.generated_at_utc ? ` · ${formatUtcDateTime(report.generated_at_utc)}` : ""}
          </p>
        </div>
        <div className="ffx-badges">
          <span className="ffx-badge">{SCOPE_LABELS[report.dataset_scope]}</span>
          {report.split && <span className="ffx-badge ffx-badge-neutral">Split: {report.split}</span>}
          {report.status && (
            <span
              className={
                report.status === "complete" ? "ffx-badge" : "ffx-badge ffx-badge-warning"
              }
            >
              {report.status}
            </span>
          )}
          <span className="ffx-badge ffx-badge-neutral">
            Budget cap: max {report.budget_per_hour}/hr
          </span>
          <span className={report.is_synthetic ? "ffx-badge ffx-badge-warning" : "ffx-badge"}>
            {report.is_synthetic ? "Synthetic" : "Held-out / Local"}
          </span>
        </div>
      </div>

      {report.is_synthetic && (
        <p className="ffx-muted">
          These scores describe a separate synthetic benchmark and do not measure this investigation.
        </p>
      )}
      {report.window_start && report.window_end && (
        <p className="ffx-muted" style={{ margin: "0 0 12px" }}>
          Window: {formatUtcDateTime(report.window_start)} → {formatUtcDateTime(report.window_end)}
          {report.tie_break_rule ? ` · Tie-break: ${report.tie_break_rule}` : ""}
        </p>
      )}

      {report.methods.length === 0 ? (
        <AsyncStateView
          state="empty"
          title="No method runs in this report"
          message="This evaluation record contains zero compared ranking methods."
        />
      ) : (
        <div className="ffx-table-wrap">
          <table className="ffx-table">
            <thead>
              <tr>
                <th scope="col">Method</th>
                <th scope="col">Status</th>
                <th scope="col" className="ffx-num">
                  Reviews / cap
                </th>
                <th scope="col" className="ffx-num">
                  Precision
                </th>
                {isCustomScope ? (
                  <>
                    <th scope="col" className="ffx-num">
                      Unique ring coverage
                    </th>
                    <th scope="col" className="ffx-num">
                      Duplicate reviews
                    </th>
                  </>
                ) : (
                  <th scope="col" className="ffx-num">
                    IBM transfer coverage
                  </th>
                )}
                <th scope="col" className="ffx-num">
                  Merchant control flagged
                </th>
                <th scope="col" className="ffx-num">
                  Runtime
                </th>
              </tr>
            </thead>
            <tbody>
              {report.methods.map((row) => {
                const reqLabel =
                  RANKING_METHOD_LABELS[row.requested_method] ?? row.requested_method;
                const actLabel = RANKING_METHOD_LABELS[row.actual_method] ?? row.actual_method;
                const isFallback = row.fallback_used || row.requested_method !== row.actual_method;

                return (
                  <tr key={`${row.requested_method}:${row.actual_method}`}>
                    <td>
                      <strong>{reqLabel}</strong>
                      {isFallback && (
                        <div className="ffx-muted">Applied: {actLabel}</div>
                      )}
                      {row.model_version && (
                        <div className="ffx-muted">{row.model_version}</div>
                      )}
                    </td>
                    <td>
                      {isFallback ? (
                        <span
                          className="ffx-badge ffx-badge-warning"
                          title={row.fallback_reason ?? "Fallback active"}
                        >
                          Fallback
                        </span>
                      ) : (
                        <span className="ffx-badge">Native</span>
                      )}
                      {isFallback && row.fallback_reason && (
                        <div className="ffx-muted">{row.fallback_reason}</div>
                      )}
                    </td>
                    <td className="ffx-num">
                      {formatSafeNumber(row.reviews_selected)} (max {row.budget_per_hour}/hr)
                    </td>
                    <td className="ffx-num">
                      {formatRatio(row.precision_numerator, row.precision_denominator, {
                        includeCounts: true,
                      })}
                    </td>
                    {isCustomScope ? (
                      <>
                        <td className="ffx-num">
                          {formatRatio(
                            row.unique_networks_credited,
                            row.planted_networks_total,
                            { includeCounts: true },
                          )}
                        </td>
                        <td className="ffx-num">
                          {row.duplicate_reviews === null || row.duplicate_reviews === undefined
                            ? "N/A"
                            : formatSafeNumber(row.duplicate_reviews)}
                        </td>
                      </>
                    ) : (
                      <td className="ffx-num">
                        {formatRatio(
                          row.ibm_labeled_transfers_covered,
                          row.ibm_labeled_transfers_total,
                          { includeCounts: true },
                        )}
                      </td>
                    )}
                    <td className="ffx-num">
                      {formatRatio(row.merchant_control_flagged, row.merchant_control_total, {
                        includeCounts: true,
                      })}
                    </td>
                    <td className="ffx-num">{formatRuntimeMs(row.runtime_ms)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {((report.exclusions && report.exclusions.length > 0) ||
        (report.limitations && report.limitations.length > 0)) && (
        <div className="ffx-muted" style={{ marginTop: 12, display: "grid", gap: 4 }}>
          {report.exclusions && report.exclusions.length > 0 && (
            <div>
              <strong>Exclusions:</strong> {report.exclusions.join(" · ")}
            </div>
          )}
          {report.limitations && report.limitations.length > 0 && (
            <div>
              <strong>Limitations:</strong> {report.limitations.join(" · ")}
            </div>
          )}
        </div>
      )}
    </section>
  );
}
