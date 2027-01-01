import cytoscape from "cytoscape";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Maximize, Minus, Plus, X } from "lucide-react";
import { formatTransferAmount, money, type Snapshot, type Transfer } from "../lib/case";

type Props = {
  data: Snapshot;
  selected: string;
  choose: (id: string) => void;
  dark: boolean;
  active: boolean;
};

type LayoutMode = "layered" | "force" | "circle";

type HoverInfo = {
  x: number;
  y: number;
  title: string;
  detail: string;
} | null;

type NodeFlow = {
  currency: string | null;
  mixed: boolean;
  incoming: number;
  outgoing: number;
  net: number;
};

type PulseSegment = {
  key: string;
  p0: { x: number; y: number };
  p1: { x: number; y: number };
  p2: { x: number; y: number };
  color: string;
  duration: number;
};

type DeltaPop = {
  key: string;
  accountId: string;
  x: number;
  y: number;
  text: string;
  tone: "in" | "out";
};

function transferMinor(t: Transfer): { amount: number | null; currency: string | null } {
  const currency = t.paid_currency ?? t.currency ?? (t.amount_paise != null ? "INR" : null);
  const amount = t.paid_minor ?? t.amount_paise ?? null;
  return {
    amount: typeof amount === "number" && Number.isFinite(amount) ? amount : null,
    currency: currency ? currency.toUpperCase() : null,
  };
}

function computeNodeFlows(data: Snapshot): Map<string, NodeFlow> {
  const flows = new Map<string, NodeFlow>();
  for (const n of data.nodes) {
    flows.set(n.id, { currency: null, mixed: false, incoming: 0, outgoing: 0, net: 0 });
  }
  const apply = (id: string, kind: "in" | "out", amount: number | null, currency: string | null) => {
    const f = flows.get(id) ?? { currency: null, mixed: false, incoming: 0, outgoing: 0, net: 0 };
    if (amount === null || !currency) {
      f.mixed = true;
    } else if (f.currency && f.currency !== currency) {
      f.mixed = true;
    } else {
      f.currency = currency;
      if (kind === "in") f.incoming += amount;
      else f.outgoing += amount;
      f.net = f.incoming - f.outgoing;
    }
    flows.set(id, f);
  };
  for (const t of data.transfers) {
    const { amount, currency } = transferMinor(t);
    apply(t.sender_id, "out", amount, currency);
    apply(t.receiver_id, "in", amount, currency);
  }
  return flows;
}

function formatFlowSublabel(flow: NodeFlow | undefined, displayValue: number | null): string {
  if (!flow || flow.mixed) return "Multi-ccy";
  if (flow.currency !== "INR") return flow.currency || "";
  if (flow.incoming === 0 && flow.outgoing > 0) {
    return "Sent " + money(Math.round(displayValue ?? flow.outgoing));
  }
  const val = Math.round(displayValue ?? flow.net);
  if (val < 0) return "Net −" + money(Math.abs(val));
  return money(val);
}

function targetDisplayNumber(flow: NodeFlow | undefined): number | null {
  if (!flow || flow.mixed || flow.currency !== "INR") return null;
  return flow.incoming === 0 && flow.outgoing > 0 ? flow.outgoing : flow.net;
}

function computeNodePositions(data: Snapshot, existing?: Map<string, { x: number; y: number }>) {
  const [a, b] = data.anchor_accounts;
  const sources = new Set(data.transfers.filter((t) => t.receiver_id === a).map((t) => t.sender_id));
  const targets = new Set(data.transfers.filter((t) => t.sender_id === b).map((t) => t.receiver_id));
  const layer = (id: string) =>
    id === a ? 1 : id === b ? 2 : targets.has(id) ? 3 : sources.has(id) ? 0 : 4;
  const columns = Array.from({ length: 5 }, (_, i) => data.nodes.filter((n) => layer(n.id) === i));
  const position = new Map<string, { x: number; y: number }>();
  columns.forEach((nodes, i) =>
    nodes.forEach(({ id }, n) => {
      const locked = existing?.get(id);
      position.set(
        id,
        locked ?? { x: i * 226, y: (n - (nodes.length - 1) / 2) * 102 },
      );
    }),
  );
  return { position, targets, layer };
}

function nodeLabel(id: string, sub: string) {
  const head = id.length > 10 ? id.slice(0, 8) + "…" : id;
  return sub ? `${head}\n${sub}` : head;
}

function nodeWidth(id: string, sub: string) {
  const len = Math.max(id.length > 10 ? 9 : id.length, sub.length);
  return Math.max(76, Math.min(148, 22 + len * 8.4));
}

function bezierPoint(
  p0: { x: number; y: number },
  p1: { x: number; y: number },
  p2: { x: number; y: number },
  t: number,
) {
  const mt = 1 - t;
  return {
    x: mt * mt * p0.x + 2 * mt * t * p1.x + t * t * p2.x,
    y: mt * mt * p0.y + 2 * mt * t * p1.y + t * t * p2.y,
  };
}

function edgeControlPoints(edge: cytoscape.EdgeSingular) {
  const p0 = edge.sourceEndpoint();
  const p2 = edge.targetEndpoint();
  const mid = edge.midpoint();
  const cy = edge.cy();
  const zoom = cy.zoom();
  const pan = cy.pan();
  const toRendered = (pt: { x: number; y: number }) => ({
    x: pt.x * zoom + pan.x,
    y: pt.y * zoom + pan.y,
  });
  // Solve quadratic Bezier midpoint formula M = 0.25*P0 + 0.5*P1 + 0.25*P2 for P1.
  const r0 = toRendered(p0);
  const r2 = toRendered(p2);
  const rm = toRendered(mid);
  const r1 = {
    x: 2 * rm.x - 0.5 * (r0.x + r2.x),
    y: 2 * rm.y - 0.5 * (r0.y + r2.y),
  };
  return { p0: r0, p1: r1, p2: r2 };
}

function useReducedMotion() {
  const [reduced, setReduced] = useState(false);
  useEffect(() => {
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    setReduced(mq.matches);
    const handler = (e: MediaQueryListEvent) => setReduced(e.matches);
    mq.addEventListener("change", handler);
    return () => mq.removeEventListener("change", handler);
  }, []);
  return reduced;
}

export function Network({ data, selected, choose, dark, active }: Props) {
  const holder = useRef<HTMLDivElement>(null);
  const graph = useRef<cytoscape.Core | null>(null);
  const chooseRef = useRef(choose);
  chooseRef.current = choose;

  const caseKeyRef = useRef("");
  const lockedPosRef = useRef<Map<string, { x: number; y: number }>>(new Map());
  const prevTransferIdsRef = useRef<Set<string>>(new Set());
  const prevBalancesRef = useRef<Map<string, number>>(new Map());
  const animFrameRef = useRef<number>(0);
  const pulseRafRef = useRef<number>(0);
  const popTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const activeEdgesRef = useRef<string[]>([]);

  const [layoutMode, setLayoutMode] = useState<LayoutMode>("layered");
  const [focusedAccount, setFocusedAccount] = useState<string | null>(null);
  const [hoverInfo, setHoverInfo] = useState<HoverInfo>(null);
  const [pulses, setPulses] = useState<PulseSegment[]>([]);
  const [pulsePhase, setPulsePhase] = useState(0);
  const [pops, setPops] = useState<DeltaPop[]>([]);
  const reducedMotion = useReducedMotion();

  const flows = useMemo(() => computeNodeFlows(data), [data]);

  const fit = useCallback(() => {
    graph.current?.fit(undefined, 38);
  }, []);

  function zoom(factor: number) {
    const cy = graph.current;
    if (cy)
      cy.zoom({
        level: cy.zoom() * factor,
        renderedPosition: { x: cy.width() / 2, y: cy.height() / 2 },
      });
  }

  const focusedTransfers = useMemo(() => {
    if (!focusedAccount) return { incoming: [], outgoing: [] };
    return {
      incoming: data.transfers.filter((t) => t.receiver_id === focusedAccount),
      outgoing: data.transfers.filter((t) => t.sender_id === focusedAccount),
    };
  }, [data.transfers, focusedAccount]);

  const syncPulses = useCallback(() => {
    const cy = graph.current;
    if (!cy) return;
    const green = dark ? "#41d49d" : "#00805e";
    const amber = "#d99b38";
    const next: PulseSegment[] = [];
    for (const id of activeEdgesRef.current) {
      const edge = cy.getElementById("t:" + id);
      if (edge.empty()) continue;
      const { p0, p1, p2 } = edgeControlPoints(edge);
      next.push({
        key: id,
        p0,
        p1,
        p2,
        color: edge.hasClass("later") ? amber : green,
        duration: edge.hasClass("return") ? 1800 : 1400,
      });
    }
    setPulses(next);
  }, [dark]);

  // Create persistent Cytoscape instance once per [dark, active] — never destroy on timeline scrubs.
  useEffect(() => {
    if (!active || !holder.current) return;
    const surface = dark ? "#15241f" : "#f8fbfa";
    const muted = dark ? "#8da39c" : "#829993";
    const ink = dark ? "#dbe8e3" : "#364a46";
    const green = dark ? "#41d49d" : "#00805e";

    const cy = cytoscape({
      container: holder.current,
      elements: [],
      layout: { name: "preset" },
      minZoom: 0.06,
      maxZoom: 3,
      autounselectify: true,
      boxSelectionEnabled: false,
      userZoomingEnabled: false,
      style: [
        {
          selector: "node",
          style: {
            label: "data(label)",
            shape: "round-rectangle",
            "text-wrap": "wrap",
            "text-valign": "center",
            "text-halign": "center",
            "line-height": 1.25,
            width: "data(w)",
            height: 62,
            "background-color": dark ? "#243932" : "#fff",
            "border-color": dark ? "#506d64" : "#bacdc7",
            "border-width": 1.7,
            color: ink,
            "font-size": 13,
            "font-weight": 600,
            "transition-property": "opacity, border-color, border-width, width",
            "transition-duration": 220,
          },
        },
        {
          selector: "node.relay",
          style: {
            "background-color": "#103b33",
            "border-color": "#289d7d",
            "border-width": 2.4,
            "underlay-color": "#20bb8d",
            "underlay-opacity": 0.14,
            "underlay-padding": 6,
            "underlay-shape": "round-rectangle",
            color: "#fff",
            height: 68,
            "font-size": 14,
          },
        },
        {
          selector: "node.recipient",
          style: {
            "background-color": dark ? "#2e4740" : "#dbf3ea",
            "border-color": "#76bba4",
          },
        },
        {
          selector: "node.focused",
          style: {
            "border-color": green,
            "border-width": 3.2,
            "underlay-color": green,
            "underlay-opacity": 0.24,
            "underlay-padding": 8,
            "underlay-shape": "round-rectangle",
          },
        },
        {
          selector: "node.dimmed",
          style: { opacity: 0.25 },
        },
        {
          selector: "edge",
          style: {
            label: "data(label)",
            width: 1.9,
            "curve-style": "bezier",
            "target-arrow-shape": "triangle",
            "target-arrow-color": muted,
            "line-color": muted,
            "arrow-scale": 1.15,
            "text-background-color": surface,
            "text-background-opacity": 1,
            "text-background-padding": "4px",
            "text-background-shape": "roundrectangle",
            "font-size": 12.5,
            "font-weight": 500,
            color: ink,
            "text-rotation": "autorotate",
            "transition-property": "opacity, width, line-color",
            "transition-duration": 200,
          },
        },
        {
          selector: "edge.later",
          style: {
            "line-style": "dashed",
            "line-color": "#c68732",
            "target-arrow-color": "#c68732",
          },
        },
        {
          selector: "edge.return",
          style: {
            "curve-style": "unbundled-bezier",
            "control-point-distances": [216],
            "control-point-weights": [0.5],
          },
        },
        {
          selector: "edge.dimmed",
          style: { opacity: 0.18 },
        },
        {
          selector: "edge.focus",
          style: {
            label: "data(amount)",
            color: green,
            "font-size": 14.5,
            "font-weight": 700,
            "line-color": green,
            "target-arrow-color": green,
            width: 3.8,
            "z-index": 10,
            opacity: 1,
          },
        },
      ],
    });
    graph.current = cy;
    caseKeyRef.current = "";

    cy.on("tap", "edge", (e) => {
      chooseRef.current(e.target.data("ref"));
    });

    cy.on("tap", "node", (e) => {
      const acct = e.target.data("accountId") as string;
      setFocusedAccount((prev) => (prev === acct ? null : acct));
    });

    cy.on("tap", (e) => {
      if (e.target === cy) setFocusedAccount(null);
    });

    cy.on("mouseover", "edge", (e) => {
      if (holder.current) holder.current.style.cursor = "pointer";
      const pos = e.renderedPosition;
      const d = e.target.data();
      setHoverInfo({
        x: pos.x,
        y: pos.y,
        title: `${d.ref} · ${d.sender} → ${d.receiver}`,
        detail: `${d.amount} · Click to inspect`,
      });
    });

    cy.on("mouseover", "node", (e) => {
      if (holder.current) holder.current.style.cursor = "pointer";
      const pos = e.renderedPosition;
      const acct = e.target.data("accountId") as string;
      const inCount = e.target.incomers("edge").length;
      const outCount = e.target.outgoers("edge").length;
      const flowTxt = e.target.data("sub") as string;
      setHoverInfo({
        x: pos.x,
        y: pos.y,
        title: `Account ${acct}${flowTxt ? " · " + flowTxt : ""}`,
        detail: `${inCount} in · ${outCount} out · Click to focus`,
      });
    });

    cy.on("mouseout", "node, edge", () => {
      if (holder.current) holder.current.style.cursor = "grab";
      setHoverInfo(null);
    });

    cy.on("pan zoom resize", () => {
      syncPulses();
    });

    const resize = new ResizeObserver(() => {
      cy.resize();
      cy.fit(undefined, 38);
      syncPulses();
    });
    resize.observe(holder.current);

    return () => {
      cancelAnimationFrame(animFrameRef.current);
      if (popTimerRef.current) clearTimeout(popTimerRef.current);
      resize.disconnect();
      cy.destroy();
      graph.current = null;
    };
  }, [dark, active, syncPulses]);

  // Smoothly diff nodes/edges in place, animate balances, and pop +/- deltas for new transfers.
  useEffect(() => {
    const cy = graph.current;
    if (!cy || !active) return;

    const nextCaseKey = `${data.run_id}:${data.case_id}`;
    const isNewCase = caseKeyRef.current !== nextCaseKey;
    if (isNewCase) {
      caseKeyRef.current = nextCaseKey;
      lockedPosRef.current = new Map();
      prevTransferIdsRef.current = new Set();
      prevBalancesRef.current = new Map();
      setFocusedAccount(null);
      setHoverInfo(null);
      setPops([]);
    }

    const { position, targets, layer } = computeNodePositions(data, lockedPosRef.current);
    lockedPosRef.current = position;

    const desiredNodeIds = new Set(data.nodes.map((n) => "n:" + n.id));
    const desiredEdgeIds = new Set(data.transfers.map((t) => "t:" + t.transfer_id));
    const newlyAddedTransfers: Transfer[] = [];

    for (const t of data.transfers) {
      if (!isNewCase && !prevTransferIdsRef.current.has(t.transfer_id)) {
        newlyAddedTransfers.push(t);
      }
    }

    cy.batch(() => {
      // Remove nodes/edges no longer visible (e.g. when rewinding time).
      cy.edges().forEach((el) => {
        if (!desiredEdgeIds.has(el.id())) el.remove();
      });
      cy.nodes().forEach((el) => {
        if (!desiredNodeIds.has(el.id())) el.remove();
      });

      // Add or update nodes in place.
      for (const { id } of data.nodes) {
        const flow = flows.get(id);
        const targetVal = targetDisplayNumber(flow);
        const prevVal = prevBalancesRef.current.get(id);
        const sub = formatFlowSublabel(flow, prevVal ?? targetVal);
        const cls = data.anchor_accounts.includes(id) ? "relay" : targets.has(id) ? "recipient" : "";
        const existing = cy.getElementById("n:" + id);
        if (existing.empty()) {
          cy.add({
            group: "nodes",
            position: position.get(id),
            classes: cls,
            data: {
              id: "n:" + id,
              accountId: id,
              sub,
              label: nodeLabel(id, sub),
              w: nodeWidth(id, sub),
            },
          });
        } else {
          existing.data({
            sub,
            label: nodeLabel(id, sub),
            w: nodeWidth(id, sub),
          });
          existing.classes(cls);
        }
      }

      // Add or update edges in place.
      for (const t of data.transfers) {
        const cls = [
          data.later_evidence_ids.includes(t.transfer_id) ? "later" : "",
          layer(t.receiver_id) < layer(t.sender_id) ? "return" : "",
          selected === t.transfer_id ? "focus" : "",
        ]
          .filter(Boolean)
          .join(" ");
        const amt = formatTransferAmount(t);
        const edgeLabel = t.transfer_id.length > 12 ? t.transfer_id.slice(0, 10) + "…" : t.transfer_id;
        const existing = cy.getElementById("t:" + t.transfer_id);
        if (existing.empty()) {
          cy.add({
            group: "edges",
            classes: cls,
            data: {
              id: "t:" + t.transfer_id,
              ref: t.transfer_id,
              source: "n:" + t.sender_id,
              target: "n:" + t.receiver_id,
              sender: t.sender_id,
              receiver: t.receiver_id,
              label: edgeLabel,
              amount: amt,
            },
          });
        } else {
          existing.classes(cls);
          existing.data({ amount: amt, label: edgeLabel });
        }
      }
    });

    if (isNewCase) {
      cy.fit(undefined, 38);
    }

    // Smoothly tick changed INR node balances from previous → target.
    cancelAnimationFrame(animFrameRef.current);
    const changes: { id: string; from: number; to: number; flow: NodeFlow }[] = [];
    for (const { id } of data.nodes) {
      const flow = flows.get(id);
      const to = targetDisplayNumber(flow);
      if (!flow || to === null) continue;
      const from = prevBalancesRef.current.get(id) ?? to;
      if (!isNewCase && !reducedMotion && Math.abs(to - from) >= 1) {
        changes.push({ id, from, to, flow });
      } else {
        const sub = formatFlowSublabel(flow, to);
        const node = cy.getElementById("n:" + id);
        if (!node.empty()) {
          node.data({ sub, label: nodeLabel(id, sub), w: nodeWidth(id, sub) });
        }
      }
      prevBalancesRef.current.set(id, to);
    }

    if (changes.length > 0) {
      const started = performance.now();
      const duration = 520;
      const tick = (now: number) => {
        const raw = Math.min(1, (now - started) / duration);
        const eased = 1 - Math.pow(1 - raw, 3);
        cy.batch(() => {
          for (const c of changes) {
            const val = c.from + (c.to - c.from) * eased;
            const sub = formatFlowSublabel(c.flow, val);
            const node = cy.getElementById("n:" + c.id);
            if (!node.empty()) {
              node.data({ sub, label: nodeLabel(c.id, sub), w: nodeWidth(c.id, sub) });
            }
          }
        });
        if (raw < 1) {
          animFrameRef.current = requestAnimationFrame(tick);
        }
      };
      animFrameRef.current = requestAnimationFrame(tick);
    }

    // Pop brief "-₹X" / "+₹X" badges above accounts affected by newly arrived transfers.
    if (newlyAddedTransfers.length > 0 && !reducedMotion) {
      const stamp = Date.now();
      const nextPops: DeltaPop[] = [];
      for (const t of newlyAddedTransfers.slice(-3)) {
        const { amount, currency } = transferMinor(t);
        if (amount === null || currency !== "INR") continue;
        const src = cy.getElementById("n:" + t.sender_id);
        const dst = cy.getElementById("n:" + t.receiver_id);
        if (!src.empty()) {
          const pos = src.renderedPosition();
          nextPops.push({
            key: `${stamp}-out-${t.transfer_id}`,
            accountId: t.sender_id,
            x: pos.x,
            y: pos.y - 38,
            text: "−" + money(amount),
            tone: "out",
          });
        }
        if (!dst.empty()) {
          const pos = dst.renderedPosition();
          nextPops.push({
            key: `${stamp}-in-${t.transfer_id}`,
            accountId: t.receiver_id,
            x: pos.x,
            y: pos.y - 38,
            text: "+" + money(amount),
            tone: "in",
          });
        }
      }
      if (nextPops.length > 0) {
        setPops(nextPops);
        if (popTimerRef.current) clearTimeout(popTimerRef.current);
        popTimerRef.current = setTimeout(() => setPops([]), 1500);
      }
    }

    // Track which edges get the glowing traveling money dot.
    const activeIds = new Set<string>();
    if (selected) activeIds.add(selected);
    for (const t of newlyAddedTransfers) activeIds.add(t.transfer_id);
    activeEdgesRef.current = Array.from(activeIds);
    prevTransferIdsRef.current = new Set(data.transfers.map((t) => t.transfer_id));

    requestAnimationFrame(syncPulses);
  }, [data, flows, selected, active, reducedMotion, syncPulses]);

  // Smoothly update focused account dimming.
  useEffect(() => {
    const cy = graph.current;
    if (!cy) return;
    cy.elements().removeClass("focused dimmed");
    if (!focusedAccount) return;
    const target = cy.getElementById("n:" + focusedAccount);
    if (target.empty()) return;
    const neighborhood = target.closedNeighborhood();
    cy.elements().not(neighborhood).addClass("dimmed");
    target.addClass("focused");
  }, [focusedAccount, data, dark, active]);

  // Animate traveling glowing dot along active edge(s).
  useEffect(() => {
    if (!active || reducedMotion || pulses.length === 0) return;
    const start = performance.now();
    const loop = (now: number) => {
      setPulsePhase(now - start);
      pulseRafRef.current = requestAnimationFrame(loop);
    };
    pulseRafRef.current = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(pulseRafRef.current);
  }, [active, reducedMotion, pulses.length]);

  const applyLayout = useCallback(
    (mode: LayoutMode) => {
      setLayoutMode(mode);
      const cy = graph.current;
      if (!cy) return;

      if (mode === "layered") {
        const { position } = computeNodePositions(data);
        lockedPosRef.current = position;
        const positionMap = Object.fromEntries(
          Array.from(position.entries(), ([id, coords]) => [`n:${id}`, coords]),
        );
        cy.layout({
          name: "preset",
          positions: positionMap,
          fit: true,
          padding: 38,
          animate: true,
          animationDuration: 260,
          stop: () => syncPulses(),
        }).run();
      } else if (mode === "force") {
        cy.layout({
          name: "cose",
          fit: true,
          padding: 42,
          animate: true,
          animationDuration: 320,
          nodeRepulsion: () => 5800,
          idealEdgeLength: () => 120,
          stop: () => {
            cy.nodes().forEach((n) => {
              lockedPosRef.current.set(n.data("accountId"), { ...n.position() });
            });
            syncPulses();
          },
        }).run();
      } else {
        cy.layout({
          name: "circle",
          fit: true,
          padding: 42,
          animate: true,
          animationDuration: 260,
          stop: () => {
            cy.nodes().forEach((n) => {
              lockedPosRef.current.set(n.data("accountId"), { ...n.position() });
            });
            syncPulses();
          },
        }).run();
      }
    },
    [data, syncPulses],
  );

  return (
    <div className="canvas">
      <div
        ref={holder}
        className="graph"
        aria-label="Directed transfer graph. Select a transfer in the ledger for keyboard access."
      />

      {!reducedMotion && pulses.length > 0 && (
        <svg className="ff-graph-overlay" aria-hidden="true">
          <defs>
            <filter id="ff-dot-glow" x="-80%" y="-80%" width="260%" height="260%">
              <feGaussianBlur stdDeviation="3" result="blur" />
              <feMerge>
                <feMergeNode in="blur" />
                <feMergeNode in="SourceGraphic" />
              </feMerge>
            </filter>
          </defs>
          {pulses.map((seg) => {
            const t = (pulsePhase % seg.duration) / seg.duration;
            const pt = bezierPoint(seg.p0, seg.p1, seg.p2, t);
            const tail = bezierPoint(seg.p0, seg.p1, seg.p2, Math.max(0, t - 0.08));
            return (
              <g key={seg.key}>
                <circle cx={tail.x} cy={tail.y} r="3.5" fill={seg.color} opacity="0.35" />
                <circle
                  cx={pt.x}
                  cy={pt.y}
                  r="5.5"
                  fill={seg.color}
                  filter="url(#ff-dot-glow)"
                />
                <circle cx={pt.x} cy={pt.y} r="2.2" fill="#ffffff" />
              </g>
            );
          })}
        </svg>
      )}

      {pops.length > 0 && (
        <div className="ff-pop-layer" aria-hidden="true">
          {pops.map((p) => (
            <span
              key={p.key}
              className={`ff-delta-pop ff-delta-${p.tone}`}
              style={{ left: p.x, top: p.y }}
            >
              {p.text}
            </span>
          ))}
        </div>
      )}

      <div className="ff-graph-controls" role="group" aria-label="Graph layout">
        {(["layered", "force", "circle"] as const).map((mode) => (
          <button
            key={mode}
            type="button"
            className={layoutMode === mode ? "is-active" : undefined}
            aria-pressed={layoutMode === mode}
            onClick={() => applyLayout(mode)}
          >
            {mode === "layered" ? "Layered" : mode === "force" ? "Force" : "Circle"}
          </button>
        ))}
      </div>

      {focusedAccount && (
        <div className="ff-node-focus" role="status" aria-label="Focused account">
          <div className="ff-node-focus-head">
            <strong>Account {focusedAccount}</strong>
            <span>
              {focusedTransfers.incoming.length} in · {focusedTransfers.outgoing.length} out
            </span>
            <button
              type="button"
              className="ff-node-clear"
              aria-label="Clear account focus"
              onClick={() => setFocusedAccount(null)}
            >
              <X />
            </button>
          </div>
          {(focusedTransfers.incoming.length > 0 || focusedTransfers.outgoing.length > 0) && (
            <div className="ff-node-chips">
              {[...focusedTransfers.incoming, ...focusedTransfers.outgoing].map((t) => (
                <button
                  key={t.transfer_id}
                  type="button"
                  className={selected === t.transfer_id ? "is-active" : undefined}
                  onClick={() => choose(t.transfer_id)}
                >
                  {t.transfer_id} ({t.sender_id}→{t.receiver_id})
                </button>
              ))}
            </div>
          )}
        </div>
      )}

      {hoverInfo && (
        <div
          className="ff-graph-tooltip"
          style={{ left: hoverInfo.x, top: hoverInfo.y }}
          aria-hidden="true"
        >
          <strong>{hoverInfo.title}</strong>
          <span>{hoverInfo.detail}</span>
        </div>
      )}

      <div className="ff-zoom">
        <button aria-label="Zoom in" onClick={() => zoom(1.2)}>
          <Plus />
        </button>
        <button aria-label="Zoom out" onClick={() => zoom(1 / 1.2)}>
          <Minus />
        </button>
        <button aria-label="Fit graph" onClick={fit}>
          <Maximize />
        </button>
      </div>
      <div className="legend">
        <span>Forwarding account</span>
        <span>Selected transfer</span>
        {data.later_evidence_ids.length > 0 && <span>Later evidence</span>}
      </div>
    </div>
  );
}
