"use client";

import { AlertTriangle, CheckCircle2, Info } from "lucide-react";
import {
  RANKING_METHOD_LABELS,
  type RankingStatusInfo,
} from "../../lib/extended-api";

export type RankingStatusBannerProps = {
  status: RankingStatusInfo;
  /** Optional model or rule-set version tag override. */
  versionLabel?: string | null;
};

/**
 * Displays requested vs actual ranking method, model availability badge, and
 * explicit fallback reason. Fallback is ALWAYS visible — never hidden silently.
 */
export function RankingStatusBanner({ status, versionLabel }: RankingStatusBannerProps) {
  const requestedLabel = RANKING_METHOD_LABELS[status.requested_method] ?? status.requested_method;
  const actualLabel = RANKING_METHOD_LABELS[status.actual_method] ?? status.actual_method;
  const version = versionLabel ?? status.model_version ?? null;
  const isFallback = status.fallback_used || status.requested_method !== status.actual_method;
  const Icon = isFallback ? AlertTriangle : status.model_available ? CheckCircle2 : Info;

  return (
    <div
      className={`ffx ffx-banner${isFallback ? " ffx-banner-fallback" : ""}`}
      role={isFallback ? "alert" : "status"}
      aria-live={isFallback ? "polite" : undefined}
      data-fallback-used={String(isFallback)}
    >
      <Icon size={18} aria-hidden="true" style={{ marginTop: 2, flexShrink: 0 }} />
      <div className="ffx-banner-content">
        <div className="ffx-banner-row">
          <span>
            Requested: <strong>{requestedLabel}</strong>
          </span>
          <span aria-hidden="true">→</span>
          <span>
            Applied: <strong>{actualLabel}</strong>
          </span>
          {version && <span className="ffx-badge ffx-badge-neutral">{version}</span>}
          <span className={status.model_available ? "ffx-badge" : "ffx-badge ffx-badge-neutral"}>
            {status.model_available ? "Model available" : "Model unavailable"}
          </span>
          {isFallback && <span className="ffx-badge ffx-badge-warning">Fallback active</span>}
        </div>

        {isFallback && (
          <p className="ffx-banner-note">
            {status.fallback_reason ||
              `Requested "${requestedLabel}" is unavailable. Cases are ranked using "${actualLabel}".`}
          </p>
        )}

        {status.warnings
          .filter((w) => !isFallback || w !== status.fallback_reason)
          .map((warning) => (
            <p key={warning} className="ffx-banner-note ffx-muted">
              {warning}
            </p>
          ))}
      </div>
    </div>
  );
}
