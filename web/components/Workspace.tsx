"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { FileUp, Moon, Sun, ScanLine, Store, Timer, FileSpreadsheet, X, RotateCcw } from "lucide-react";
import {
  fetchSamples,
  loadSampleById,
  message,
  request,
  sampleRun,
  upload,
  type CurrencyBucketTotal,
  type Run,
  type SampleLoadResponse,
  type SampleOption,
} from "../lib/case";
import {
  DEFAULT_DATASET_SOURCES,
  hostedDemo,
  fetchEvaluations,
  type ApiAvailabilityResult,
  type DatasetSourceId,
  type DatasetSourceOption,
  type EvaluationReport,
} from "../lib/extended-api";
import { formatOriginalAmount } from "../lib/formatters";
import { DatasetSourceSelector, EvaluationComparisonTable } from "./extended";
import { Investigation } from "./Investigation";
import { Simulator } from "./Simulator";
import { MerchantCheck } from "./MerchantCheck";

const sections = [
  { label: "Investigation", icon: ScanLine },
  { label: "Merchant check", icon: Store },
  { label: "Hold simulator", icon: Timer },
];

const IBM_SYNTHETIC_SAMPLE_ID = "ibm-hi-small-synthetic";

function formatCurrencyTotals(
  totals: Record<string, CurrencyBucketTotal | string | number> | undefined,
): { currency: string; formatted: string; rows?: number }[] {
  if (!totals) return [];
  return Object.entries(totals)
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([currency, value]) => {
      if (value && typeof value === "object" && "exact_decimal_sum" in value) {
        return {
          currency,
          rows: value.row_count,
          formatted: formatOriginalAmount({
            rawDecimal: String(value.exact_decimal_sum),
            currency,
          }),
        };
      }
      return {
        currency,
        formatted: formatOriginalAmount({ rawDecimal: String(value), currency }),
      };
    });
}

function SampleCurrencySummary({ sample }: { sample: SampleLoadResponse }) {
  const paidRows = useMemo(
    () => formatCurrencyTotals(sample.paid_by_currency),
    [sample.paid_by_currency],
  );
  const receivedRows = useMemo(
    () => formatCurrencyTotals(sample.received_by_currency),
    [sample.received_by_currency],
  );

  return (
    <section
      className="ffx ffx-card"
      aria-label="Loaded synthetic IBM sample summary"
      style={{ marginTop: 14 }}
    >
      <div className="ffx-header">
        <div>
          <h2 className="ffx-title">
            Prepared IBM sample · {sample.sample_id}
          </h2>
          <p className="ffx-subtitle">
            {sample.timestamp_assumption} Original paid and received currencies preserved — no FX
            conversion applied.
          </p>
        </div>
        <div className="ffx-badges">
          {sample.is_synthetic && <span className="ffx-badge ffx-badge-warning">Synthetic</span>}
          <span className="ffx-badge ffx-badge-neutral">
            {sample.counts.accepted_rows} accepted
          </span>
          {sample.counts.duplicate_rows > 0 && (
            <span className="ffx-badge ffx-badge-neutral">
              {sample.counts.duplicate_rows} duplicates
            </span>
          )}
          {typeof sample.counts.rejected_rows === "number" && sample.counts.rejected_rows > 0 && (
            <span className="ffx-badge ffx-badge-neutral">
              {sample.counts.rejected_rows} rejected
            </span>
          )}
          <span className="ffx-badge">
            {sample.cross_currency_rows} cross-currency
          </span>
        </div>
      </div>

      <div className="ffx-table-wrap">
        <table className="ffx-table">
          <thead>
            <tr>
              <th scope="col">Leg</th>
              <th scope="col">Original currency</th>
              <th scope="col" className="ffx-num">
                Rows
              </th>
              <th scope="col" className="ffx-num">
                Exact total (no FX conversion)
              </th>
            </tr>
          </thead>
          <tbody>
            {paidRows.map((row) => (
              <tr key={`paid:${row.currency}`}>
                <td>Paid</td>
                <td>{row.currency}</td>
                <td className="ffx-num">{row.rows ?? "—"}</td>
                <td className="ffx-num">
                  <strong>{row.formatted}</strong>
                </td>
              </tr>
            ))}
            {receivedRows.map((row) => (
              <tr key={`recv:${row.currency}`}>
                <td>Received</td>
                <td>{row.currency}</td>
                <td className="ffx-num">{row.rows ?? "—"}</td>
                <td className="ffx-num">
                  <strong>{row.formatted}</strong>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {sample.warnings.length > 0 && (
        <div className="ffx-muted" style={{ marginTop: 10, display: "grid", gap: 4 }}>
          {sample.warnings.map((w) => (
            <div key={w}>{w}</div>
          ))}
        </div>
      )}
    </section>
  );
}

export function Workspace({ relay, merchant }: { relay: string; merchant: string }) {
  const [tab, setTab] = useState(0);
  const [ready, setReady] = useState(false);
  const [dark, setDark] = useState(false);
  const [run, setRun] = useState<Run>();
  const [sample, setSample] = useState(true);
  const [sourceId, setSourceId] = useState<DatasetSourceId>("sample_relay");
  const [loadedSample, setLoadedSample] = useState<SampleLoadResponse>();
  const [availableSamples, setAvailableSamples] = useState<SampleOption[]>([]);
  // Follow the successfully loaded run, including after a failed dataset switch.
  const evaluationScope = loadedSample ? "ibm_transfer_coverage" : "custom_case_ranking";
  const [evaluation, setEvaluation] = useState<
    ApiAvailabilityResult<EvaluationReport> | { status: "loading" }
  >({ status: "loading" });
  const [evalRetry, setEvalRetry] = useState(0);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const seq = useRef(0);
  const activeAbort = useRef<AbortController | null>(null);

  function cancelActive() {
    activeAbort.current?.abort();
    const next = new AbortController();
    activeAbort.current = next;
    return next;
  }

  async function load(file?: File) {
    const task = ++seq.current;
    const ac = cancelActive();
    setBusy(true);
    setError("");
    try {
      const next = await (file ? upload(file, ac.signal) : sampleRun("transfers.csv", relay));
      if (task !== seq.current || ac.signal.aborted) return;
      setRun(next);
      setSample(!file);
      setLoadedSample(undefined);
      setSourceId(file ? "custom_csv" : "sample_relay");
      if (file) setTab(0);
    } catch (e) {
      if (e instanceof DOMException && e.name === "AbortError") return;
      if (task === seq.current) setError(message(e));
    } finally {
      if (task === seq.current) setBusy(false);
    }
  }

  async function loadPreparedIbmSample() {
    const task = ++seq.current;
    const ac = cancelActive();
    setBusy(true);
    setError("");
    try {
      const loaded = await loadSampleById(IBM_SYNTHETIC_SAMPLE_ID, ac.signal);
      const runDetail = await request<Run>("/runs/" + encodeURIComponent(loaded.run_id), {
        signal: ac.signal,
      });
      if (task !== seq.current || ac.signal.aborted) return;
      const mergedWarnings = [...new Set([...(runDetail.warnings ?? []), ...(loaded.warnings ?? [])])];
      setRun({ ...runDetail, warnings: mergedWarnings });
      setSample(false);
      setLoadedSample(loaded);
      setSourceId("ibm_hi_small");
      setTab(0);
    } catch (e) {
      if (e instanceof DOMException && e.name === "AbortError") return;
      if (task === seq.current) setError(message(e));
    } finally {
      if (task === seq.current) setBusy(false);
    }
  }

  useEffect(() => {
    setReady(true);
    setDark(document.documentElement.dataset.theme === "dark");
    void load();
    return () => activeAbort.current?.abort();
  }, [relay]);

  useEffect(() => {
    const ac = new AbortController();
    fetchSamples(ac.signal)
      .then((list) => {
        if (!ac.signal.aborted) setAvailableSamples(list);
      })
      .catch(() => {
        if (!ac.signal.aborted) setAvailableSamples([]);
      });
    return () => ac.abort();
  }, []);

  useEffect(() => {
    const ac = new AbortController();
    setEvaluation({ status: "loading" });
    fetchEvaluations({ datasetScope: evaluationScope, signal: ac.signal })
      .then((res) => {
        if (!ac.signal.aborted) setEvaluation(res);
      })
      .catch((e) => {
        if (e instanceof DOMException && e.name === "AbortError") return;
        if (!ac.signal.aborted) {
          setEvaluation({
            status: "error",
            endpoint: "/api/v1/evaluations",
            message: message(e),
          });
        }
      });
    return () => ac.abort();
  }, [evaluationScope, evalRetry]);

  const datasetSources = useMemo<DatasetSourceOption[]>(() => {
    const ibmSample = availableSamples.find(
      (s) => s.id === IBM_SYNTHETIC_SAMPLE_ID && s.available,
    );
    const sources = hostedDemo
      ? DEFAULT_DATASET_SOURCES.filter((src) => src.id !== "custom_csv")
      : DEFAULT_DATASET_SOURCES;
    return sources.map((src) => {
      if (src.id !== "ibm_hi_small") return src;
      if (!ibmSample) return src;
      return {
        ...src,
        label: ibmSample.label || src.label,
        description:
          ibmSample.description ||
          "Prepared synthetic IBM HI-Small fixture preserving bank+account IDs and original currencies (no FX conversion).",
        available: true,
        unavailableReason: undefined,
        isSynthetic: ibmSample.is_synthetic,
      };
    });
  }, [availableSamples]);

  function handleSourceSelect(next: DatasetSourceId) {
    if (next === "custom_csv") {
      input.current?.click();
      return;
    }
    if (next === "sample_relay") {
      setTab(0);
      void load();
      return;
    }
    if (next === "merchant_check") {
      setSourceId("merchant_check");
      setTab(1);
      return;
    }
    if (next === "ibm_hi_small") {
      void loadPreparedIbmSample();
    }
  }

  function switchTheme() {
    const name = dark ? "light" : "dark";
    document.documentElement.dataset.theme = name;
    setDark(!dark);
    try {
      localStorage.setItem("ff-theme", name);
    } catch {
      /* optional preference */
    }
  }

  return (
    <div className="ff">
      <header className="ff-top">
        <div className="ff-wrap ff-header">
          <a className="ff-brand" href="/">
            <span aria-hidden="true" />
            FreezeFrame
          </a>
          <nav aria-label="Investigation tools">
            {sections.map(({ label, icon: Icon }, i) => (
              <button
                disabled={!ready}
                key={label}
                aria-current={tab === i ? "page" : undefined}
                onClick={() => setTab(i)}
              >
                <Icon size={17} />
                {label}
              </button>
            ))}
          </nav>
          <div className="ff-actions">
            <button className="icon" onClick={switchTheme} aria-label="Toggle theme">
              {dark ? <Sun /> : <Moon />}
            </button>
            {hostedDemo ? (
              <span title="Demo data only — don’t enter real personal details.">Demo data</span>
            ) : (
              <>
                <input
                  hidden
                  type="file"
                  accept=".csv,text/csv"
                  aria-label="Transaction CSV"
                  ref={input}
                  onChange={(e) => {
                    const file = e.currentTarget.files?.[0];
                    if (file) void load(file);
                    e.currentTarget.value = "";
                  }}
                />
                <button
                  disabled={busy}
                  className="primary"
                  onClick={() => input.current?.click()}
                  title="Upload an INR CSV (up to 10 MB)"
                >
                  <FileUp /> {busy ? "Loading…" : "Upload CSV"}
                </button>
              </>
            )}
          </div>
        </div>
      </header>
      <main className="ff-wrap">
        {error && (
          <div className="notice error" role="alert">
            <span>
              {error} {run && "Your current investigation is unchanged."}
            </span>
            {run ? (
              <button className="icon" aria-label="Dismiss error" onClick={() => setError("")}>
                <X />
              </button>
            ) : (
              <button onClick={() => load()}>Retry sample</button>
            )}
          </div>
        )}
        <div hidden={tab !== 0}>
          {run ? (
            <Investigation
              key={run.run_id}
              run={run}
              sample={sample}
              dark={dark}
              active={tab === 0}
              reset={() => load()}
            />
          ) : (
            <div className="blank">
              <FileSpreadsheet />
              {busy
                ? "Loading demo case…"
                : hostedDemo ? "Couldn’t load the demo. Reload to retry."
                : "Start the backend and retry, or upload a CSV."}
            </div>
          )}
          {loadedSample && run?.run_id === loadedSample.run_id && (
            <SampleCurrencySummary sample={loadedSample} />
          )}
          <details className="ff-advanced">
            <summary>Advanced details · Data source &amp; benchmark</summary>
            <div className="ff-advanced-body">
              <DatasetSourceSelector
                selectedId={sourceId}
                sources={datasetSources}
                disabled={busy}
                onSelect={handleSourceSelect}
              />
              <EvaluationComparisonTable
                result={
                  evaluation.status === "ready" && evaluation.data.dataset_scope !== evaluationScope
                    ? { status: "loading" }
                    : evaluation
                }
                onRetry={() => setEvalRetry((r) => r + 1)}
              />
            </div>
          </details>
        </div>
        {tab === 1 && <MerchantCheck merchant={merchant} relay={relay} />}
        {tab === 2 && <Simulator />}
        <footer className="ff-foot">
          <span>FreezeFrame · Demo data only — no real accounts or holds</span>
          {!sample && tab === 0 && (
            <button onClick={() => load()}>
              <RotateCcw /> Return to demo
            </button>
          )}
          <span>UTC</span>
        </footer>
      </main>
    </div>
  );
}
