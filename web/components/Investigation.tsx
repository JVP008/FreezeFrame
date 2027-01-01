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

type TimelineEventPin = {
  ms: number;
  iso: string;
  label: string;
  detail: string;
  transferId: string;
  isLater: boolean;
};

function Timeline({
  run,
  iso,
  change,
  active,
  pins,
  onPickTransfer,
}: {
  run: Run;
  iso: string;
  change: (s: string) => void;
  active: boolean;
  pins: TimelineEventPin[];
  onPickTransfer: (id: string) => void;
}) {
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState<1 | 2>(1);
  const lo = Date.parse(run.window_start),
    hi = Date.parse(run.window_end),
    current = Date.parse(iso);
  const span = hi - lo || 1;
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
      const tick = setTimeout(() => seek(current + step), speed === 2 ? 800 : 1600);
      return () => clearTimeout(tick);
    }
  }, [playing, active, current, hi, step, speed]);
  const betweenDays = day(run.window_start) !== day(run.window_end);
  const pct = Math.max(0, Math.min(100, ((current - lo) / span) * 100));
  return (
    <div className="ff-timeline ff-timeline-expanded">
      <div className="line ff-timeline-head">
        <b>
          <Clock3 /> Timeline
        </b>
        <div className="ff-timeline-meta">
          <button
            type="button"
            className="ff-speed-btn"
            aria-label={`Playback speed ${speed}x`}
            title="Switch playback speed"
            onClick={() => setSpeed((s) => (s === 1 ? 2 : 1))}
          >
            {speed}×
          </button>
          <label className="ff-cutoff" title="Pick a time in UTC">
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
        <div className="track ff-track-expanded">
          <div className="ff-pins-rail" aria-label="Visible transfer moments">
            {pins.map((pin) => {
              const left = Math.max(0, Math.min(100, ((pin.ms - lo) / span) * 100));
              const isCurrent = Math.abs(pin.ms - current) <= 500;
              return (
                <button
                  key={pin.iso}
                  type="button"
                  className={[
                    "ff-pin",
                    pin.isLater ? "ff-pin-later" : "",
                    isCurrent ? "ff-pin-active" : "",
                  ]
                    .filter(Boolean)
                    .join(" ")}
                  style={{ left: `${left}%` }}
                  aria-label={`Jump to ${pin.label} (${pin.detail})`}
                  title={`${pin.label} · ${pin.detail}`}
                  onClick={() => {
                    setPlaying(false);
                    seek(pin.ms);
                    onPickTransfer(pin.transferId);
                  }}
                >
                  <span className="ff-pin-tip" aria-hidden="true">
                    {pin.label} · {pin.detail}
                  </span>
                </button>
              );
            })}
          </div>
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
            style={{ backgroundSize: pct + "% 100%" }}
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
        <h2>Why it was flagged</h2>
        <span className="tag alert-tag">Fast pass-through</span>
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
      <h3>Key signals</h3>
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
          <h3>Seen later</h3>
          {data.later_reasons.map((s, i) => (
            <p key={i}>{explain(s)}</p>
          ))}
        </>
      )}
      <div className="caution">
        <ShieldQuestion />
        <div>
          <b>Could be a normal shop payout</b>
          <p>Check invoices before freezing — fast movement alone isn’t proof.</p>
        </div>
      </div>
      {data.assumptions.length > 0 && (
        <details>
          <summary>Timing notes ({data.assumptions.length})</summary>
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
          Transfers <span className="count">{data.transfers.length}</span>
        </h2>
        {current && <output>{transferText(current)}</output>}
      </div>
      <div className="ff-scroll">
        <div className="ledger-head">
          <span>ID</span>
          <span>From → To</span>
          <span>Sent · UTC</span>
          <span>Seen · UTC</span>
          <span>When</span>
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
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const communitySeq = useRef(0);
  const key = JSON.stringify([run.run_id, iso, method, caseId, retry]);
  // Keep the last snapshot visible while fetching the next timestamp to eliminate flicker.
  const isStale = snapshot !== undefined && snapshot.key !== key;
  const result = snapshot;
  const { queue, data, error } = result || {};
  const activeCaseId = data?.case_id ?? "";
  const timelinePins: TimelineEventPin[] = (() => {
    if (!data) return [];
    const grouped = new Map<string, { ms: number; ids: string[]; firstDetail: string; isLater: boolean }>();
    for (const t of data.transfers) {
      const ts = t.occurred_at;
      const ms = Date.parse(ts);
      const isLater = data.later_evidence_ids.includes(t.transfer_id);
      const prev = grouped.get(ts);
      if (prev) {
        prev.ids.push(t.transfer_id);
        prev.isLater = prev.isLater || isLater;
      } else {
        grouped.set(ts, {
          ms,
          ids: [t.transfer_id],
          firstDetail: `${t.transfer_id} ${t.sender_id}→${t.receiver_id} (${formatTransferAmount(t)})`,
          isLater,
        });
      }
    }
    return Array.from(grouped.entries())
      .map(([ts, g]) => ({
        ms: g.ms,
        iso: ts,
        label: clock(ts),
        detail: g.ids.length > 1 ? `${g.ids.length} transfers` : g.firstDetail,
        transferId: g.ids[g.ids.length - 1],
        isLater: g.isLater,
      }))
      .sort((a, b) => a.ms - b.ms);
  })();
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
  const rankingStatus = queue
    ? deriveRankingStatus({
        requested_method: queue.requested_method,
        method: queue.method,
        model_version: data?.model_version ?? null,
        warnings: queue.warnings,
      })
    : undefined;
  const fallbackActive = Boolean(
    rankingStatus &&
      (rankingStatus.fallback_used || rankingStatus.requested_method !== rankingStatus.actual_method),
  );
  return (
    <>
      <div className="ff-heading">
        <div>
          <h1>Investigation</h1>
          <div className="metadata">
            <FileSpreadsheet />
            <span title={run.run_id}>{sample ? "Demo data" : run.source_name}</span>
            <span>{day(iso)}</span>
            <span>{run.counts.accepted_rows} transfers</span>
            {run.counts.duplicate_rows > 0 && (
              <span>{run.counts.duplicate_rows} duplicates skipped</span>
            )}
          </div>
        </div>
        <div className="line controls">
          {!sample && (
            <button className="secondary" onClick={reset}>
              <RotateCcw />
              Demo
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
      {fallbackActive && rankingStatus && (
        <div className="ff-fallback-inline" role="alert">
          <CircleAlert size={16} aria-hidden="true" />
          <span>
            {rankingStatus.fallback_reason ||
              "Trained model unavailable — showing rule-based ranking instead."}
          </span>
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
          Showing {queue.cases.length} of {queue.total} cases.
        </p>
      )}
      <div className="ff-columns">
        <section className="panel flow">
          <div className="panel-title">
            <h2>
              <NetworkIcon />
              Money flow
            </h2>
            <span className={isStale ? "ff-updating-pill" : undefined}>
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
                  ? "Couldn’t load transfers"
                  : queue
                    ? "Nothing flagged at this time"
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
                      ? "Move the slider forward to see later transfers."
                      : "No transfers matched the rules."}
                  </span>
                )
              )}
            </div>
          )}
          <Timeline
            run={run}
            iso={iso}
            change={setIso}
            active={active}
            pins={timelinePins}
            onPickTransfer={choose}
          />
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
              <ReviewTools data={data} key={result?.key || key} />
            </>
          ) : (
            <div className="blank">
              <Timer />
              <b>{queue ? "No flag yet" : "Why it was flagged"}</b>
              {queue && "Move forward on the timeline to check later activity."}
            </div>
          )}
        </aside>
      </div>
      {data && <Ledger data={data} selected={selected} choose={choose} />}
      {(rankingStatus || (data && communityResult)) && (
        <details
          className="ff-advanced"
          open={advancedOpen}
          onToggle={(e) => setAdvancedOpen(e.currentTarget.open)}
        >
          <summary>Advanced details · Ranking &amp; graph breakdown</summary>
          <div className="ff-advanced-body">
            {rankingStatus && <RankingStatusBanner status={rankingStatus} />}
            {data && communityResult && (
              <>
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
              </>
            )}
            {data && (
              <div className="run-meta">
                {data.run_id} · {data.case_id} · {data.model_version}
              </div>
            )}
          </div>
        </details>
      )}
    </>
  );
}
