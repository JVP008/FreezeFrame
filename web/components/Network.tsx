import cytoscape from "cytoscape";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Maximize, Minus, Plus, X } from "lucide-react";
import { money, type Snapshot } from "../lib/case";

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

function computeNodePositions(data: Snapshot) {
  const [a, b] = data.anchor_accounts;
  const sources = new Set(data.transfers.filter((t) => t.receiver_id === a).map((t) => t.sender_id));
  const targets = new Set(data.transfers.filter((t) => t.sender_id === b).map((t) => t.receiver_id));
  const layer = (id: string) =>
    id === a ? 1 : id === b ? 2 : targets.has(id) ? 3 : sources.has(id) ? 0 : 4;
  const columns = Array.from({ length: 5 }, (_, i) => data.nodes.filter((n) => layer(n.id) === i));
  const position = new Map<string, { x: number; y: number }>();
  columns.forEach((nodes, i) =>
    nodes.forEach(({ id }, n) => position.set(id, { x: i * 221, y: (n - (nodes.length - 1) / 2) * 90 })),
  );
  return { position, targets, layer };
}

function elements(data: Snapshot) {
  const { position, targets, layer } = computeNodePositions(data);
  return [
    ...data.nodes.map(({ id }) => ({
      position: position.get(id),
      classes: data.anchor_accounts.includes(id) ? "relay" : targets.has(id) ? "recipient" : "",
      data: {
        id: "n:" + id,
        accountId: id,
        label: id.length > 10 ? id.slice(0, 8) + "…" : id,
        w: Math.max(56, Math.min(120, 14 + id.length * 11)),
      },
    })),
    ...data.transfers.map((t) => ({
      classes: [
        data.later_evidence_ids.includes(t.transfer_id) ? "later" : "",
        layer(t.receiver_id) < layer(t.sender_id) ? "return" : "",
      ].join(" "),
      data: {
        id: "t:" + t.transfer_id,
        ref: t.transfer_id,
        source: "n:" + t.sender_id,
        target: "n:" + t.receiver_id,
        sender: t.sender_id,
        receiver: t.receiver_id,
        label: t.transfer_id.length > 12 ? t.transfer_id.slice(0, 10) + "…" : t.transfer_id,
        amount: money(t.amount_paise),
      },
    })),
  ];
}

export function Network({ data, selected, choose, dark, active }: Props) {
  const holder = useRef<HTMLDivElement>(null);
  const graph = useRef<cytoscape.Core | null>(null);
  const chooseRef = useRef(choose);
  chooseRef.current = choose;

  const [layoutMode, setLayoutMode] = useState<LayoutMode>("layered");
  const [focusedAccount, setFocusedAccount] = useState<string | null>(null);
  const [hoverInfo, setHoverInfo] = useState<HoverInfo>(null);

  const fit = useCallback(() => {
    graph.current?.fit(undefined, 34);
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

  useEffect(() => {
    setFocusedAccount(null);
    setHoverInfo(null);
  }, [data]);

  useEffect(() => {
    if (!active) return;
    const surface = dark ? "#15241f" : "#f8fbfa",
      muted = dark ? "#8da39c" : "#829993";
    const ink = dark ? "#dbe8e3" : "#364a46",
      green = dark ? "#41d49d" : "#00805e";
    const cy = cytoscape({
      container: holder.current!,
      elements: elements(data),
      layout: { name: "preset", fit: true, padding: 34 },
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
            "text-valign": "center",
            width: "data(w)",
            height: 55,
            "background-color": dark ? "#243932" : "#fff",
            "border-color": dark ? "#506d64" : "#bacdc7",
            "border-width": 1.7,
            color: ink,
            "font-size": 17,
            "font-weight": 600,
            "transition-property": "opacity, border-color, border-width",
            "transition-duration": 150,
          },
        },
        {
          selector: "node.relay",
          style: {
            "background-color": "#103b33",
            "border-color": "#289d7d",
            "border-width": 2.5,
            "underlay-color": "#20bb8d",
            "underlay-opacity": 0.13,
            "underlay-padding": 6,
            "underlay-shape": "round-rectangle",
            color: "#fff",
            height: 62,
            width: 65,
            "font-size": 21,
          },
        },
        {
          selector: "node.recipient",
          style: { "background-color": dark ? "#2e4740" : "#dbf3ea", "border-color": "#76bba4" },
        },
        {
          selector: "node.focused",
          style: {
            "border-color": green,
            "border-width": 3.2,
            "underlay-color": green,
            "underlay-opacity": 0.22,
            "underlay-padding": 8,
            "underlay-shape": "round-rectangle",
          },
        },
        {
          selector: "node.dimmed",
          style: { opacity: 0.28 },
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
            "font-size": 13,
            "font-weight": 500,
            color: ink,
            "text-rotation": "autorotate",
            "transition-property": "opacity, width, line-color",
            "transition-duration": 150,
          },
        },
        {
          selector: "edge.later",
          style: { "line-style": "dashed", "line-color": "#c68732", "target-arrow-color": "#c68732" },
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
            "font-size": 15,
            "font-weight": 700,
            "line-color": green,
            "target-arrow-color": green,
            width: 4,
            "z-index": 10,
            opacity: 1,
          },
        },
      ],
    });
    graph.current = cy;

    cy.on("tap", "edge", (e) => {
      chooseRef.current(e.target.data("ref"));
    });

    cy.on("tap", "node", (e) => {
      const acct = e.target.data("accountId") as string;
      setFocusedAccount((prev) => (prev === acct ? null : acct));
    });

    cy.on("tap", (e) => {
      if (e.target === cy) {
        setFocusedAccount(null);
      }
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
      setHoverInfo({
        x: pos.x,
        y: pos.y,
        title: `Account ${acct}`,
        detail: `${inCount} in · ${outCount} out · Click to focus`,
      });
    });

    cy.on("mouseout", "node, edge", () => {
      if (holder.current) holder.current.style.cursor = "grab";
      setHoverInfo(null);
    });

    const resize = new ResizeObserver(() => {
      cy.resize();
      fit();
    });
    resize.observe(holder.current!);
    return () => {
      resize.disconnect();
      cy.destroy();
      graph.current = null;
    };
  }, [data, dark, active, fit]);

  useEffect(() => {
    const cy = graph.current;
    if (!cy) return;
    cy.edges().removeClass("focus");
    if (selected) {
      cy.getElementById("t:" + selected).addClass("focus");
    }
  }, [data, selected, dark, active]);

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

  const applyLayout = useCallback(
    (mode: LayoutMode) => {
      setLayoutMode(mode);
      const cy = graph.current;
      if (!cy) return;

      if (mode === "layered") {
        const { position } = computeNodePositions(data);
        const positionMap = Object.fromEntries(
          Array.from(position.entries(), ([id, coords]) => [`n:${id}`, coords]),
        );
        cy.layout({
          name: "preset",
          positions: positionMap,
          fit: true,
          padding: 34,
          animate: true,
          animationDuration: 260,
        }).run();
      } else if (mode === "force") {
        cy.layout({
          name: "cose",
          fit: true,
          padding: 40,
          animate: true,
          animationDuration: 320,
          nodeRepulsion: () => 5500,
          idealEdgeLength: () => 110,
        }).run();
      } else {
        cy.layout({
          name: "circle",
          fit: true,
          padding: 38,
          animate: true,
          animationDuration: 260,
        }).run();
      }
    },
    [data],
  );

  return (
    <div className="canvas">
      <div
        ref={holder}
        className="graph"
        aria-label="Directed transfer graph. Select a transfer in the ledger for keyboard access."
      />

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
