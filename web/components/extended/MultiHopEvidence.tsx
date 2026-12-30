"use client";

import { AlertTriangle, ArrowRight, GitBranch } from "lucide-react";
import type { ExtendedTransfer, MultiHopTraceResult } from "../../lib/extended-api";
import {
  formatOriginalAmount,
  formatSafeNumber,
  formatUtcDateTime,
} from "../../lib/formatters";
import { AsyncStateView } from "./AsyncStateView";

export type MultiHopEvidenceProps = {
  trace: MultiHopTraceResult;
  selectedTransferId?: string;
  onSelectTransfer?: (transferId: string) => void;
};

function formatTransferAmount(t: ExtendedTransfer): string {
  const paidCode = t.paid_currency ?? t.currency ?? "INR";
  const paidMinor = t.paid_minor ?? t.amount_paise ?? null;
  const paidScale = t.paid_currency_scale ?? 2;
  const paidStr = formatOriginalAmount({
    minorUnits: paidMinor,
    rawDecimal: t.paid_raw,
    currency: paidCode,
    scale: paidScale,
  });

  // Preserve cross-currency paid vs received separately — never convert to INR!
  const recvCode = t.received_currency ?? null;
  const recvMinor = t.received_minor ?? null;
  const recvScale = t.received_currency_scale ?? 2;
  const differs =
    recvCode !== null &&
    (recvCode.toUpperCase() !== paidCode.toUpperCase() ||
      (recvMinor !== null && paidMinor !== null && recvMinor !== paidMinor) ||
      (t.received_raw && t.paid_raw && t.received_raw !== t.paid_raw));

  if (!differs) return paidStr;
  const recvStr = formatOriginalAmount({
    minorUnits: recvMinor,
    rawDecimal: t.received_raw,
    currency: recvCode,
    scale: recvScale,
  });
  return `${paidStr} → ${recvStr}`;
}

/**
 * Ordered hop-by-hop transfer path viewer (GR-05) with explicit UTC timestamps,
 * original currency preservation, and search truncation warning banner.
 */
export function MultiHopEvidence({
  trace,
  selectedTransferId,
  onSelectTransfer,
}: MultiHopEvidenceProps) {
  const { truncation } = trace;

  return (
    <section className="ffx ffx-card" aria-label={`Multi-hop trace from ${trace.start_account}`}>
      <div className="ffx-header">
        <div>
          <h2 className="ffx-title">
            <GitBranch size={18} aria-hidden="true" />
            Multi-hop transfer path
          </h2>
          <p className="ffx-subtitle">
            Start: <strong>{trace.start_account}</strong> · Cutoff {formatUtcDateTime(trace.as_of)}
          </p>
        </div>
        <div className="ffx-badges">
          <span className="ffx-badge ffx-badge-neutral">
            Max {formatSafeNumber(truncation.max_hops)} hops
          </span>
          <span className="ffx-badge ffx-badge-neutral">
            Inspected {formatSafeNumber(truncation.inspected_transfers)} /{" "}
            {formatSafeNumber(truncation.max_transfers)}
          </span>
        </div>
      </div>

      {truncation.truncated && (
        <div className="ffx-banner ffx-banner-fallback" role="alert" style={{ marginBottom: 14 }}>
          <AlertTriangle size={18} aria-hidden="true" style={{ flexShrink: 0, marginTop: 2 }} />
          <div className="ffx-banner-content">
            <div className="ffx-banner-row">
              <strong>Search truncated</strong>
              <span className="ffx-badge ffx-badge-warning">
                {formatSafeNumber(truncation.inspected_transfers)} /{" "}
                {formatSafeNumber(truncation.max_transfers)} transfers inspected
              </span>
            </div>
            <p className="ffx-banner-note">
              {truncation.truncation_reason ||
                `Traversal stopped at the safety bound (max ${truncation.max_hops} hops or ${truncation.max_transfers} transfers per starting account). Additional downstream paths were not explored.`}
            </p>
          </div>
        </div>
      )}

      {trace.steps.length === 0 ? (
        <AsyncStateView
          state="empty"
          title="No ordered hops visible"
          message="No time-ordered outgoing transfers were visible at this cutoff."
        />
      ) : (
        <ol className="ffx-hop-list" aria-label="Ordered transfer hops">
          {trace.steps.map((step) => {
            const t = step.transfer;
            const isSelected = selectedTransferId === t.transfer_id;
            return (
              <li key={`${step.hop_index}:${t.transfer_id}`}>
                <button
                  type="button"
                  className="ffx-hop-item"
                  aria-pressed={isSelected}
                  onClick={() => onSelectTransfer?.(t.transfer_id)}
                >
                  <span className="ffx-badge">Hop {step.hop_index}</span>
                  <div className="ffx-hop-route">
                    <strong>{t.transfer_id}</strong>
                    <span>{t.sender_id}</span>
                    <ArrowRight size={13} aria-hidden="true" />
                    <span>{t.receiver_id}</span>
                    {step.is_later_evidence && (
                      <span className="ffx-badge ffx-badge-warning">Later</span>
                    )}
                    {t.source_row_id && (
                      <span className="ffx-muted">({t.source_row_id})</span>
                    )}
                  </div>
                  <div className="ffx-hop-meta">
                    <strong>{formatTransferAmount(t)}</strong>
                    <span className="ffx-muted">
                      Sent {formatUtcDateTime(t.occurred_at)}
                    </span>
                    {step.visible_from && step.visible_from !== t.occurred_at && (
                      <span className="ffx-muted">
                        Visible {formatUtcDateTime(step.visible_from)}
                      </span>
                    )}
                  </div>
                </button>
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}
