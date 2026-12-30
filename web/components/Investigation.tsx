import { useEffect, useRef, useState } from "react";
import {
  ArrowRight,
  ChevronLeft,
  ChevronRight,
  CircleAlert,
  Clock3,
  FileSpreadsheet,
  ListFilter,
  Network as NetworkIcon,
  Pause,
  Play,
  RotateCcw,
  ScanSearch,
  ShieldQuestion,
  Timer,
  Waypoints,
} from "lucide-react";
import {
  casePath,
  clock,
  day,
  explain,
  formatTransferAmount,
  message,
  methodNames,
  query,
  request,
  transferText,
  type Run,
  type Queue,
  type Snapshot,
} from "../lib/case";
import {
  deriveRankingStatus,
  fetchCaseCommunities,
  type ApiAvailabilityResult,
  type CommunitySnapshot,
} from "../lib/extended-api";
import { CommunityPanel, MultiHopEvidence, RankingStatusBanner } from "./extended";
import { Network } from "./Network";
import { PatternBadges } from "./PatternBadges";
import { ReviewTools } from "./ReviewTools";

type Props = { run: Run; sample: boolean; active: boolean; dark: boolean; reset: () => void };
type Result = { key: string; queue?: Queue; data?: Snapshot; error?: string };
type CommunityResult = ApiAvailabilityResult<CommunitySnapshot> | { status: "loading" };

function Timeline({
  run,
  iso,
  change,
  active,
}: {
  run: Run;
  iso: string;
  change: (s: string) => void;
  active: boolean;
}) {
  const [playing, setPlaying] = useState(false);
  const lo = Date.parse(run.window_start),
    hi = Date.parse(run.window_end),
    current = Date.parse(iso);
  const step = Math.max(1000, Math.min(60000, hi - lo), Math.ceil((hi - lo) / 120));
  function seek(ms: number) {
    change(ms >= hi ? run.window_end : ms <= lo ? run.window_start : new Date(ms).toISOString());
  }
  useEffect(() => {
    if (!active || current >= hi) {
      setPlaying(false);
      return;
    }
    if (playing) {
      const tick = setTimeout(() => seek(current + step), 1250);
      return () => clearTimeout(tick);
    }
  }, [playing, active, current, hi, step]);
  const betweenDays = day(run.window_start) !== day(run.window_end);
  return (
    <div className="ff-timeline">
      <div className="line">
        <b>
          <Clock3 /> Evidence timeline
        </b>
        <label className="ff-cutoff" title="Set the cutoff in UTC">
          <input
            aria-label="Snapshot time UTC"
            type={betweenDays ? "datetime-local" : "time"}
            step={1}
            value={new Date(current).toISOString().slice(betweenDays ? 0 : 11, 19)}
            onChange={(e) => {
              const value = e.target.value;
              if (!value) return;
              const ms = Date.parse((betweenDays ? "" : iso.slice(0, 10) + "T") + value + "Z");
              if (Number.isFinite(ms)) seek(ms);
            }}
          />{" "}
          UTC
        </label>
      </div>
      <div className="scrub">
        <button
          aria-label="Step back"
          className="icon"
          disabled={current <= lo}
          onClick={() => {
            setPlaying(false);
            seek(current - step);
          }}
        >
          <ChevronLeft />
        </button>
        <button
          className="play"
          aria-label={playing ? "Pause timeline" : "Play timeline"}
          disabled={hi <= lo}
          onClick={() => {
            if (current >= hi) seek(lo);
            setPlaying(!playing);
          }}
        >
          {playing ? <Pause /> : <Play />}
        </button>
        <button
          aria-label="Step forward"
          className="icon"
          disabled={current >= hi}
          onClick={() => {
            setPlaying(false);
            seek(current + step);
          }}
        >
          <ChevronRight />
        </button>
        <div className="track">
          <input
            type="range"
            aria-label="Evidence timeline"
            aria-valuetext={iso}
            min={lo}
            max={hi}
            step={1}
            value={current}
            disabled={hi <= lo}
            onChange={(e) => {
              setPlaying(false);
              seek(+e.target.value);
            }}
            style={{ backgroundSize: ((current - lo) / (hi - lo || 1)) * 100 + "% 100%" }}
          />
          <div className="line">
            <span>{betweenDays ? day(run.window_start) : clock(run.window_start)}</span>
            {hi - lo >= 120000 &&
              !betweenDays &&
              [1, 2, 3].map((n) => (
                <button key={n} onClick={() => seek(lo + Math.round(((hi - lo) * n) / 4))}>
                  {clock(new Date(lo + ((hi - lo) * n) / 4).toISOString())}
                </button>
              ))}
            <span>{betweenDays ? day(run.window_end) : clock(run.window_end)}</span>
          </div>
        </div>
      </div>
    </div>
  );
}

function Evidence({ data }: { data: Snapshot }) {
  return (
    <>
      <div className="line case-title">
        <h2>Case evidence</h2>
        <span className="tag alert-tag">Relay detected</span>
      </div>
      <div className="facts">
        <div>
          <small>First alert</small>
          <strong>{clock(data.first_alert_at)} UTC</strong>
        </div>
        <div>
          <small>Method</small>
          <strong>{methodNames[data.method] || data.method}</strong>
        </div>
      </div>
      <h3>Why this was flagged</h3>
      <ol className="reasons">
        {data.first_reasons.map((s, i) => (
          <li key={i}>
            <span>{i + 1}</span>
            {explain(s)}
          </li>
        ))}
      </ol>
      {data.later_reasons.length > 0 && (
        <>
          <h3>Later evidence</h3>
          {data.later_reasons.map((s, i) => (
            <p key={i}>{explain(s)}</p>
          ))}
        </>
      )}
      <div className="caution">
        <ShieldQuestion />
        <div>
          <b>Check for a merchant settlement</b>
          <p>Can a payout record explain the transfers? A relay alone does not establish fraud.</p>
        </div>
      </div>
      {data.assumptions.length > 0 && (
        <details>
          <summary>Timing assumptions ({data.assumptions.length})</summary>
          {data.assumptions.map((a) => (
            <p key={a}>{a}</p>
          ))}
        </details>
      )}
    </>
  );
}

function Ledger({
  data,
  selected,
  choose,
}: {
  data: Snapshot;
  selected: string;
  choose: (s: string) => void;
}) {
  const current = data.transfers.find((t) => t.transfer_id === selected);
  return (
    <section className="panel ledger" aria-label="Visible transfers">
      <div className="panel-title">
        <h2>
          Transfer ledger <span className="count">{data.transfers.length}</span>
        </h2>
        {current && <output>{transferText(current)}</output>}
      </div>
      <div className="ff-scroll">
        <div className="ledger-head">
          <span>Transfer</span>
          <span>Route</span>
          <span>Sent · UTC</span>
          <span>Visible · UTC</span>
          <span>Evidence</span>
          <span>Amount</span>
        </div>
        {data.transfers.map((t) => {
          const later = data.later_evidence_visible_from[t.transfer_id];
          return (
            <button
              key={t.transfer_id}
              className="ledger-row"
              aria-pressed={selected === t.transfer_id}
              onClick={() => choose(t.transfer_id)}
            >
              <b>{t.transfer_id}</b>
              <span>
                {t.sender_id} <ArrowRight /> {t.receiver_id}
              </span>
              <span title={t.occurred_at}>{clock(t.occurred_at)}</span>
              <span title={"Observed " + t.observed_at + " · Linked " + (later || t.available_at)}>
                {clock(later || t.available_at)}
              </span>
              <span>{later ? "Later" : "First alert"}</span>
              <b>{formatTransferAmount(t)}</b>
            </button>
          );
        })}
      </div>
    </section>
  );
}

export function Investigation({ run, sample, dark, active, reset }: Props) {
  const [iso, setIso] = useState(sample ? "2026-01-01T09:08:00Z" : run.window_end);
  const [method, setMethod] = useState("rules");
  const [caseId, setCaseId] = useState("");
  const [selection, choose] = useState("");
  const [retry, setRetry] = useState(0);
  const [snapshot, setSnapshot] = useState<Result>();
  const [communityState, setCommunityState] = useState<{
    key: string;
    result: CommunityResult;
  }>();
  const [communityRetry, setCommunityRetry] = useState(0);
  const communitySeq = useRef(0);
  const key = JSON.stringify([run.run_id, iso, method, caseId, retry]);
  const result = snapshot?.key === key ? snapshot : undefined;
  const { queue, data, error } = result || {};
  const activeCaseId = data?.case_id ?? "";
  const communityKey = activeCaseId
    ? JSON.stringify([run.run_id, activeCaseId, iso, communityRetry])
    : "";
  const communityResult: CommunityResult | undefined = activeCaseId
    ? communityState?.key === communityKey
      ? communityState.result
      : { status: "loading" }
    : undefined;
  useEffect(() => {
    const control = new AbortController();
    const { signal } = control;
    async function fetchSnapshot() {
      const params = query(iso, method);
      const queue = await request<Queue>(casePath(run.run_id) + "?" + params + "&limit=100", { signal });
      const id = queue.cases.find((c) => c.case_id === caseId)?.case_id ?? queue.cases[0]?.case_id;
      const data = id
        ? await request<Snapshot>(casePath(run.run_id, id) + "?" + params, { signal })
        : undefined;
      if (!signal.aborted) setSnapshot({ key, queue, data });
    }
    const timer = setTimeout(
      () =>
        fetchSnapshot().catch((err) => {
          if (!signal.aborted) setSnapshot({ key, error: message(err) });
        }),
      65,
    );
    return () => {
      clearTimeout(timer);
      control.abort();
    };
  }, [key, run.run_id, iso, method, caseId]);

  useEffect(() => {
    const seq = ++communitySeq.current;
    if (!activeCaseId || !communityKey) {
      setCommunityState(undefined);
      return;
    }
    const control = new AbortController();
    const { signal } = control;
    setCommunityState({ key: communityKey, result: { status: "loading" } });
    fetchCaseCommunities(run.run_id, activeCaseId, iso, { signal })
      .then((res) => {
        if (!signal.aborted && seq === communitySeq.current) {
          setCommunityState({ key: communityKey, result: res });
        }
      })
      .catch((err) => {
        if (err instanceof DOMException && err.name === "AbortError") return;
        if (!signal.aborted && seq === communitySeq.current) {
          setCommunityState({
            key: communityKey,
            result: {
              status: "error",
              endpoint: `/api/v1/runs/${encodeURIComponent(run.run_id)}/cases/${encodeURIComponent(activeCaseId)}/communities`,
              message: message(err),
            },
          });
        }
      });
    return () => control.abort();
  }, [communityKey, run.run_id, activeCaseId, iso, communityRetry]);

  const selected = data?.transfers.some((t) => t.transfer_id === selection)
    ? selection
    : data?.evidence_ids.at(-1) || "";
  const rankingWarnings = new Set(queue?.warnings ?? []);
  const warnings = [...new Set(run.warnings)].filter(
    (w) => !w.startsWith("Rules only.") && !rankingWarnings.has(w),
  );
  return (
    <>
      <div className="ff-heading">
        <div>
          <h1>Transfer investigation</h1>
          <div className="metadata">
            <FileSpreadsheet />
            <span title={run.run_id}>{sample ? "Synthetic sample" : run.source_name}</span>
            <span>{day(iso)}</span>
            <span>{run.counts.accepted_rows} accepted</span>
            {run.counts.duplicate_rows > 0 && (
              <span>{run.counts.duplicate_rows} duplicates removed</span>
            )}
          </div>
        </div>
        <div className="line controls">
          {!sample && (
            <button className="secondary" onClick={reset}>
              <RotateCcw />
              Sample
            </button>
          )}
          <label className="select">
            <ListFilter />
            <select
              aria-label="Ranking method"
              value={method}
              onChange={(e) => {
                setMethod(e.target.value);
                setCaseId("");
              }}
            >
              {Object.entries(methodNames).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          {queue && queue.cases.length > 0 && (
            <label className="select">
              <Waypoints />
              <select
                aria-label="Case queue"
                value={data?.case_id || ""}
                onChange={(e) => {
                  setCaseId(e.target.value);
                  choose("");
                }}
              >
                {queue.cases.map((c) => (
                  <option key={c.case_id} value={c.case_id}>
                    #{c.rank} · {c.anchor_accounts.join(" → ")} · {c.score}{" "}
                    {c.score === 1 ? "pt" : "pts"}
                  </option>
                ))}
              </select>
            </label>
          )}
        </div>
      </div>
      {queue && (
        <div style={{ marginBottom: 14 }}>
          <RankingStatusBanner
            status={deriveRankingStatus({
              requested_method: queue.requested_method,
              method: queue.method,
              model_version: data?.model_version ?? null,
              warnings: queue.warnings,
            })}
          />
        </div>
      )}
      {warnings.map((w) => (
        <div className="notice" key={w}>
          <CircleAlert />
          {w}
        </div>
      ))}
      {queue && queue.total > queue.cases.length && (
        <p>
          Showing the first {queue.cases.length} of {queue.total} cases.
        </p>
      )}
      <div className="ff-columns">
        <section className="panel flow">
          <div className="panel-title">
            <h2>
              <NetworkIcon />
              Money flow
            </h2>
            <span>
              {data
                ? data.nodes.length + " accounts · " + data.transfers.length + " transfers"
                : clock(iso) + " UTC"}
            </span>
          </div>
          {data ? (
            <Network data={data} selected={selected} choose={choose} dark={dark} active={active} />
          ) : (
            <div className="blank canvas">
              {error ? <CircleAlert /> : <ScanSearch />}
              <b>
                {error
                  ? "Unable to load evidence"
                  : queue
                    ? "No relay detected at this time"
                    : "Loading transfers…"}
              </b>
              {error ? (
                <>
                  {error}
                  <button className="secondary" onClick={() => setRetry((r) => r + 1)}>
                    Retry
                  </button>
                </>
              ) : (
                queue && (
                  <span>
                    {Date.parse(iso) < Date.parse(run.window_end)
                      ? "Advance the timeline to inspect later payments."
                      : "No visible payments qualified under the current rules."}
                  </span>
                )
              )}
            </div>
          )}
          <Timeline run={run} iso={iso} change={setIso} active={active} />
        </section>
        <aside className="panel evidence">
          {data ? (
            <>
              <Evidence data={data} />
              <PatternBadges
                caseId={data.case_id}
                firstReasons={data.first_reasons}
                laterReasons={data.later_reasons}
                communityMembers={
                  communityResult?.status === "ready" ? communityResult.data.members : null
                }
                communitiesUnavailable={communityResult?.status !== "ready"}
              />
              <ReviewTools data={data} key={key} />
            </>
          ) : (
            <div className="blank">
              <Timer />
              <b>{queue ? "No case to review" : "Case evidence"}</b>
              {queue && "Evidence will appear when a relay qualifies."}
            </div>
          )}
        </aside>
      </div>
      {data && <Ledger data={data} selected={selected} choose={choose} />}
      {data && communityResult && (
        <div style={{ display: "grid", gap: 20, marginTop: 20 }}>
          <CommunityPanel
            result={communityResult}
            onRetry={() => setCommunityRetry((r) => r + 1)}
          />
          {communityResult.status === "ready" && communityResult.data.trace && (
            <MultiHopEvidence
              trace={communityResult.data.trace}
              selectedTransferId={selected}
              onSelectTransfer={choose}
            />
          )}
        </div>
      )}
      {data && (
        <div className="run-meta">
          {data.run_id} · {data.case_id} · {data.model_version}
        </div>
      )}
    </>
  );
}
