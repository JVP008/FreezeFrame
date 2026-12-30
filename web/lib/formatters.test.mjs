import assert from "node:assert/strict";
import { describe, it } from "node:test";
import {
  formatInrPaise,
  formatOriginalAmount,
  formatRatio,
  formatRuleReasonText,
  formatRuntimeMs,
  formatSafeNumber,
  formatTruncated,
  formatUtcClock,
  formatUtcDateTime,
  formatUtcDay,
  parseUtcMs,
} from "./formatters.ts";
import {
  DEFAULT_DATASET_SOURCES,
  deriveRankingStatus,
  mapEvaluationV1ToReport,
} from "./extended-api.ts";

describe("UTC timestamp formatters", () => {
  it("normalizes explicit UTC and non-UTC offset timestamps to UTC", () => {
    assert.equal(formatUtcClock("2026-01-01T09:08:00Z"), "09:08 UTC");
    assert.equal(formatUtcClock("2026-01-01T14:38:00+05:30"), "09:08 UTC");
    assert.equal(
      formatUtcDateTime("2026-01-01T09:08:15Z"),
      "2026-01-01 09:08:15 UTC",
    );
    assert.equal(formatUtcDay("2026-01-01T09:08:00Z"), "01 Jan 2026 UTC");
  });

  it("handles missing and offset-less timestamps honestly", () => {
    assert.equal(formatUtcClock(null), "N/A");
    assert.equal(formatUtcDateTime(""), "N/A");
    assert.equal(parseUtcMs("2026-01-01T09:08:00"), null);
    assert.match(formatUtcClock("2026-01-01T09:08:00"), /offset required/i);
    assert.match(formatUtcDateTime("not-a-dateZ"), /offset required/i);
  });
});

describe("original currency formatters", () => {
  it("formats INR paise accurately without float drift", () => {
    assert.equal(formatInrPaise(250000), "₹2,500");
    assert.equal(formatInrPaise(900050), "₹9,000.5");
    assert.equal(formatInrPaise(0), "₹0");
    assert.equal(formatInrPaise(null), "N/A");
    assert.equal(
      formatOriginalAmount({ minorUnits: BigInt("123456789012"), currency: "INR", scale: 2 }),
      "₹1,23,45,67,890.12",
    );
  });

  it("preserves non-INR currencies without converting to INR", () => {
    const usd = formatOriginalAmount({ minorUnits: 12550, currency: "USD", scale: 2 });
    const eur = formatOriginalAmount({ rawDecimal: "9876.5432", currency: "EUR" });
    assert.equal(usd, "USD 125.50");
    assert.equal(eur, "EUR 9,876.5432");
    assert.ok(!usd.includes("₹"));
    assert.ok(!eur.includes("₹"));
  });

  it("flags unknown currencies explicitly instead of defaulting to INR", () => {
    const unknown = formatOriginalAmount({ minorUnits: 500, currency: "" });
    assert.match(unknown, /currency unknown/i);
    assert.ok(!unknown.includes("₹"));
  });
});

describe("numeric, ratio, and truncation formatters", () => {
  it("never outputs NaN or Infinity and renders zero denominators as N/A", () => {
    assert.equal(formatSafeNumber(NaN), "—");
    assert.equal(formatSafeNumber(Infinity), "—");
    assert.equal(formatRatio(0, 0), "N/A");
    assert.equal(formatRatio(3, 0, { includeCounts: true }), "N/A (3/0)");
    assert.equal(formatRatio(null, 5), "N/A");
    assert.equal(formatRatio(2, 4, { includeCounts: true }), "50.0% (2/4)");
    assert.equal(formatRuntimeMs(-1), "N/A");
    assert.equal(formatRuntimeMs(42.34), "42.3 ms");
    assert.equal(formatRuntimeMs(1450), "1.45 s");
  });

  it("truncates long IDs cleanly and formats rule reason paise", () => {
    assert.equal(
      formatTruncated("relay-f0ae791e36b4f80b1dbb9058", 12, { mode: "middle" }),
      "relay…b9058",
    );
    assert.equal(
      formatRuleReasonText("A forwarded 90% of recent credits via T05 (900000 paise)."),
      "A forwarded 90% of recent credits via T05 (₹9,000).",
    );
  });
});

describe("extended-api honesty helpers", () => {
  it("marks IBM HI-Small honestly as unavailable until backend endpoint lands", () => {
    const ibm = DEFAULT_DATASET_SOURCES.find((s) => s.id === "ibm_hi_small");
    assert.ok(ibm);
    assert.equal(ibm.available, false);
    assert.ok(ibm.unavailableReason && ibm.unavailableReason.length > 10);
  });

  it("derives explicit fallback metadata when requested method differs from actual method", () => {
    const status = deriveRankingStatus({
      requested_method: "model",
      method: "rules",
      model_version: "relay-rules-v1",
      warnings: ["Trained model unavailable. Ranked using relay rules."],
    });
    assert.equal(status.fallback_used, true);
    assert.equal(status.model_available, false);
    assert.match(status.fallback_reason ?? "", /unavailable/i);
  });

  it("maps evaluation-v1 payloads accurately without losing empty denominators or fallback flags", () => {
    const mapped = mapEvaluationV1ToReport({
      schema_version: "evaluation-v1",
      evaluation_id: "eval-smoke-1",
      dataset_scope: "custom_case_ranking",
      split: "dev",
      status: "incomplete",
      is_synthetic: true,
      source: "synthetic_custom_at05",
      generated_at: "2026-12-30T05:00:00Z",
      review_budget_per_hour: 5,
      tie_break_rule: "score_desc,first_alert_at_asc,case_id_asc",
      methods: [
        {
          requested_method: "model",
          actual_method: "rules",
          fallback_used: true,
          fallback_reason: "lightgbm unavailable",
          model_version: "graph-rule-v1",
          runtime_ms: 12.4,
          selected_reviews: 0,
          duplicate_review_hits: 0,
          distinct_credited_rings: 0,
          planted_rings_total: 2,
          review_precision: {
            numerator: 0,
            denominator: 0,
            value: null,
            status: "unavailable_empty_denominator",
          },
          merchant_controls_flagged: {
            numerator: 0,
            denominator: 1,
            value: 0,
            status: "ok",
          },
        },
      ],
    });
    assert.equal(mapped.budget_per_hour, 5);
    assert.equal(mapped.source_label, "synthetic_custom_at05");
    assert.equal(mapped.split, "dev");
    assert.equal(mapped.status, "incomplete");
    assert.equal(mapped.generated_at_utc, "2026-12-30T05:00:00Z");
    assert.equal(mapped.methods[0].fallback_used, true);
    assert.equal(mapped.methods[0].precision_denominator, 0);
    assert.equal(
      formatRatio(mapped.methods[0].precision_numerator, mapped.methods[0].precision_denominator),
      "N/A",
    );
    assert.equal(mapped.methods[0].planted_networks_total, 2);
  });
});
