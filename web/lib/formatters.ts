/**
 * Safe formatting utilities for FreezeFrame extended investigation UI.
 *
 * Invariants:
 * - Timestamps are ALWAYS normalized and labeled in explicit UTC.
 * - Amounts preserve original currency and minor-unit scale; never convert
 *   foreign currencies (e.g. USD/EUR) to fictitious INR.
 * - Numeric helpers never emit NaN/Infinity and render empty/null denominators
 *   honestly as "N/A" (or a caller-supplied placeholder).
 */

export const MISSING_VALUE = "N/A";
export const EM_DASH = "—";

/** Parse an ISO timestamp string strictly; returns null for missing/invalid input. */
export function parseUtcMs(iso: string | null | undefined): number | null {
  if (typeof iso !== "string") return null;
  const trimmed = iso.trim();
  if (!trimmed) return null;
  // Require an explicit timezone offset (Z or ±HH:MM / ±HHMM) so ambiguous local
  // timestamps are surfaced honestly instead of silently shifting by browser TZ.
  const hasExplicitOffset = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(trimmed);
  if (!hasExplicitOffset) return null;
  const ms = Date.parse(trimmed);
  return Number.isFinite(ms) ? ms : null;
}

/**
 * Format a timestamp as explicit UTC clock string, e.g. "09:08 UTC" or "09:08:15 UTC".
 * Returns "Invalid UTC timestamp" or "N/A" when input is malformed or missing.
 */
export function formatUtcClock(
  iso: string | null | undefined,
  options: { includeSeconds?: boolean; fallback?: string } = {},
): string {
  const { includeSeconds = false, fallback = MISSING_VALUE } = options;
  if (iso === null || iso === undefined || iso.trim() === "") return fallback;
  const ms = parseUtcMs(iso);
  if (ms === null) return "Invalid timestamp (offset required)";
  const raw = new Date(ms).toISOString().slice(11, 23); // HH:mm:ss.SSS
  const hms = raw.endsWith(".000") ? raw.slice(0, 8) : raw.replace(/\.000$/, "");
  if (!includeSeconds && hms.endsWith(":00")) {
    return `${hms.slice(0, 5)} UTC`;
  }
  return `${hms} UTC`;
}

/**
 * Format a timestamp as full explicit UTC date + time, e.g. "2026-01-01 09:08:00 UTC".
 */
export function formatUtcDateTime(
  iso: string | null | undefined,
  options: { fallback?: string } = {},
): string {
  const { fallback = MISSING_VALUE } = options;
  if (iso === null || iso === undefined || iso.trim() === "") return fallback;
  const ms = parseUtcMs(iso);
  if (ms === null) return "Invalid timestamp (offset required)";
  const isoStr = new Date(ms).toISOString();
  const datePart = isoStr.slice(0, 10);
  const timePart = isoStr.slice(11, 19);
  return `${datePart} ${timePart} UTC`;
}

/** Format a UTC calendar day, e.g. "01 Jan 2026 UTC". */
export function formatUtcDay(
  iso: string | null | undefined,
  options: { fallback?: string } = {},
): string {
  const { fallback = MISSING_VALUE } = options;
  if (iso === null || iso === undefined || iso.trim() === "") return fallback;
  const ms = parseUtcMs(iso);
  if (ms === null) return "Invalid date (offset required)";
  const formatted = new Date(ms).toLocaleDateString("en-GB", {
    day: "2-digit",
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  });
  return `${formatted} UTC`;
}

/** Normalize an ISO timestamp string to canonical UTC ISO-8601 (`...Z`), or null if invalid. */
export function toCanonicalUtcIso(iso: string | null | undefined): string | null {
  const ms = parseUtcMs(iso);
  return ms === null ? null : new Date(ms).toISOString();
}

export type CurrencyFormatInput = {
  /** Exact integer minor units (e.g. paise for INR, cents for USD/EUR). */
  minorUnits?: number | bigint | null;
  /** Exact decimal string from source payload (preferred when scale is non-standard or large). */
  rawDecimal?: string | null;
  /** ISO-4217 or source currency code (e.g. "INR", "USD", "EUR"). */
  currency?: string | null;
  /** Number of decimal digits for minorUnits (defaults to 2 for standard currencies). */
  scale?: number | null;
};

const LOCALE_BY_CURRENCY: Record<string, string> = {
  INR: "en-IN",
  USD: "en-US",
  EUR: "de-DE",
  GBP: "en-GB",
};

/**
 * Insert locale-appropriate thousands separators into an integer digit string
 * without converting through IEEE-754 floating point (preserves full precision).
 */
function groupIntegerDigits(digits: string, currency: string): string {
  if (currency === "INR" && digits.length > 3) {
    const last3 = digits.slice(-3);
    const rest = digits.slice(0, -3).replace(/\B(?=(\d{2})+(?!\d))/g, ",");
    return `${rest},${last3}`;
  }
  return digits.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
}

/**
 * Convert an integer minor-unit amount and scale into an exact decimal string
 * (e.g. minorUnits=250000, scale=2 -> "2500.00") without float rounding.
 */
function minorUnitsToDecimalString(minorUnits: number | bigint, scale: number): string | null {
  if (typeof minorUnits === "number" && (!Number.isFinite(minorUnits) || !Number.isInteger(minorUnits))) {
    return null;
  }
  const safeScale = Number.isInteger(scale) && scale >= 0 && scale <= 12 ? scale : 2;
  const zero = BigInt(0);
  const negative = typeof minorUnits === "bigint" ? minorUnits < zero : minorUnits < 0;
  const absStr = (typeof minorUnits === "bigint" ? (negative ? -minorUnits : minorUnits) : Math.abs(minorUnits)).toString();
  if (safeScale === 0) {
    return (negative ? "-" : "") + absStr;
  }
  const padded = absStr.padStart(safeScale + 1, "0");
  const splitAt = padded.length - safeScale;
  const intPart = padded.slice(0, splitAt);
  const fracPart = padded.slice(splitAt);
  return `${negative ? "-" : ""}${intPart}.${fracPart}`;
}

/**
 * Format a monetary value in its ORIGINAL currency without any FX conversion.
 *
 * - Supports INR (e.g. 250000 paise -> "₹2,500") and non-INR currencies
 *   (e.g. USD 12550 cents -> "USD 125.50", EUR 9900 cents -> "EUR 99.00").
 * - Uses exact string arithmetic for integer minor units and raw decimals to
 *   prevent floating-point drift on large values.
 * - Clearly marks unknown/missing currencies as "UNKNOWN" rather than assuming INR.
 */
export function formatOriginalAmount(input: CurrencyFormatInput): string {
  const code = (input.currency ?? "").trim().toUpperCase();
  if (!code) {
    if (input.rawDecimal && input.rawDecimal.trim()) return `${input.rawDecimal.trim()} (currency unknown)`;
    if (input.minorUnits !== null && input.minorUnits !== undefined) {
      const dec = minorUnitsToDecimalString(input.minorUnits, input.scale ?? 2);
      return dec !== null ? `${dec} (currency unknown)` : MISSING_VALUE;
    }
    return MISSING_VALUE;
  }

  // Prefer exact decimal string if explicitly provided (e.g. non-standard IBM scales).
  if (typeof input.rawDecimal === "string" && input.rawDecimal.trim() !== "") {
    const raw = input.rawDecimal.trim();
    const match = raw.match(/^(-?)(\d+)(?:\.(\d+))?$/);
    if (!match) return `${code} ${raw}`;
    const [, sign, intPart, fracPart] = match;
    const grouped = groupIntegerDigits(intPart, code);
    const trimmedFrac = fracPart ? fracPart.replace(/0+$/, "") : "";
    const formattedNum = trimmedFrac ? `${sign}${grouped}.${trimmedFrac}` : `${sign}${grouped}`;
    return code === "INR" ? `₹${formattedNum}` : `${code} ${formattedNum}`;
  }

  if (input.minorUnits === null || input.minorUnits === undefined) {
    return MISSING_VALUE;
  }
  const scale = input.scale ?? 2;
  const decimal = minorUnitsToDecimalString(input.minorUnits, scale);
  if (decimal === null) return MISSING_VALUE;

  const negative = decimal.startsWith("-");
  const unsigned = negative ? decimal.slice(1) : decimal;
  const [intPart, rawFrac = ""] = unsigned.split(".");
  const sign = negative ? "-" : "";

  if (code === "INR") {
    const grouped = groupIntegerDigits(intPart, "INR");
    const trimmedFrac = rawFrac.replace(/0+$/, "");
    return trimmedFrac ? `${sign}₹${grouped}.${trimmedFrac}` : `${sign}₹${grouped}`;
  }

  // Non-INR currencies display explicit ISO code alongside the exact original amount
  // so USD/EUR/etc. can never be mistaken for INR or converted implicitly.
  const grouped = groupIntegerDigits(intPart, code);
  const keepFrac = rawFrac.length > 0 ? (rawFrac.replace(/0+$/, "") === "" && scale === 2 ? "00" : rawFrac) : "";
  const formatted = keepFrac ? `${sign}${grouped}.${keepFrac}` : `${sign}${grouped}`;
  const isKnownIntl = Object.prototype.hasOwnProperty.call(LOCALE_BY_CURRENCY, code);
  return isKnownIntl ? `${code} ${formatted}` : `${code} ${formatted}`;
}

/** Format an integer INR paise amount concisely (e.g. 250000 -> "₹2,500"). */
export function formatInrPaise(paise: number | null | undefined): string {
  if (paise === null || paise === undefined) return MISSING_VALUE;
  return formatOriginalAmount({ minorUnits: paise, currency: "INR", scale: 2 });
}

/**
 * Format a numeric value safely; returns fallback ("—") on null, undefined, or NaN/Infinity.
 */
export function formatSafeNumber(
  value: number | null | undefined,
  options: { decimals?: number; fallback?: string } = {},
): string {
  const { decimals, fallback = EM_DASH } = options;
  if (typeof value !== "number" || !Number.isFinite(value)) return fallback;
  if (decimals !== undefined) {
    return value.toFixed(Math.max(0, Math.min(8, decimals)));
  }
  return new Intl.NumberFormat("en-US").format(value);
}

/**
 * Format a ratio from numerator / denominator safely.
 * Returns "N/A" when denominator is 0, null, undefined, or non-finite.
 * Never returns NaN or Infinity.
 */
export function formatRatio(
  numerator: number | null | undefined,
  denominator: number | null | undefined,
  options: { asPercent?: boolean; decimals?: number; includeCounts?: boolean } = {},
): string {
  const { asPercent = true, decimals = 1, includeCounts = false } = options;
  if (
    typeof numerator !== "number" ||
    typeof denominator !== "number" ||
    !Number.isFinite(numerator) ||
    !Number.isFinite(denominator) ||
    denominator <= 0
  ) {
    return includeCounts && typeof numerator === "number" && Number.isFinite(numerator)
      ? `${MISSING_VALUE} (${numerator}/0)`
      : MISSING_VALUE;
  }
  const raw = numerator / denominator;
  if (!Number.isFinite(raw)) return MISSING_VALUE;
  const formatted = asPercent ? `${(raw * 100).toFixed(decimals)}%` : raw.toFixed(decimals);
  return includeCounts ? `${formatted} (${numerator}/${denominator})` : formatted;
}

/**
 * Format a runtime duration in milliseconds safely (e.g. "42.3 ms", "1.45 s").
 */
export function formatRuntimeMs(ms: number | null | undefined): string {
  if (typeof ms !== "number" || !Number.isFinite(ms) || ms < 0) return MISSING_VALUE;
  if (ms >= 1000) return `${(ms / 1000).toFixed(2)} s`;
  if (ms >= 10) return `${ms.toFixed(1)} ms`;
  return `${ms.toFixed(2)} ms`;
}

/**
 * Truncate an identifier or text string visibly while preserving start and optional end.
 */
export function formatTruncated(
  value: string | null | undefined,
  maxLength = 20,
  options: { mode?: "end" | "middle"; fallback?: string } = {},
): string {
  const { mode = "end", fallback = EM_DASH } = options;
  if (typeof value !== "string" || value.length === 0) return fallback;
  if (maxLength < 4 || value.length <= maxLength) return value;
  if (mode === "middle") {
    const keep = Math.floor((maxLength - 1) / 2);
    return `${value.slice(0, keep)}…${value.slice(value.length - keep)}`;
  }
  return `${value.slice(0, maxLength - 1)}…`;
}

/**
 * Replace `(NNNN paise)` substrings from backend rule text with formatted INR amounts.
 */
export function formatRuleReasonText(text: string): string {
  return text.replace(/\((\d+) paise\)/g, (_, rawPaise: string) => {
    const parsed = Number(rawPaise);
    return Number.isSafeInteger(parsed) ? `(${formatInrPaise(parsed)})` : `(${rawPaise} paise)`;
  });
}
