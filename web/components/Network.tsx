import cytoscape from "cytoscape";
import { useEffect, useRef } from "react";
import { Maximize, Minus, Plus } from "lucide-react";
import { money, type Snapshot } from "../lib/case";

type Props = {
  data: Snapshot;
  selected: string;
  choose: (id: string) => void;
  dark: boolean;
  active: boolean;
};

function elements(data: Snapshot) {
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
  return [
    ...data.nodes.map(({ id }) => ({
      position: position.get(id),
      classes: data.anchor_accounts.includes(id) ? "relay" : targets.has(id) ? "recipient" : "",
      data: {
        id: "n:" + id,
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
        label: t.transfer_id.length > 12 ? t.transfer_id.slice(0, 10) + "…" : t.transfer_id,
        amount: money(t.amount_paise),
      },
    })),
  ];
}

export function Network({ data, selected, choose, dark, active }: Props) {
  const holder = useRef<HTMLDivElement>(null);
  const graph = useRef<cytoscape.Core | null>(null);
  const fit = () => graph.current?.fit(undefined, 34);
  function zoom(factor: number) {
    const cy = graph.current;
    if (cy)
      cy.zoom({
        level: cy.zoom() * factor,
        renderedPosition: { x: cy.width() / 2, y: cy.height() / 2 },
      });
  }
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
          },
        },
      ],
    });
    graph.current = cy;
    cy.on("tap", "edge", (e) => choose(e.target.data("ref")));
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
  }, [data, choose, dark, active]);
  useEffect(() => {
    const cy = graph.current;
    cy?.edges().removeClass("focus");
    cy?.getElementById("t:" + selected).addClass("focus");
  }, [data, selected, dark, active]);
  return (
    <div className="canvas">
      <div
        ref={holder}
        className="graph"
        aria-label="Directed transfer graph. Select a transfer in the ledger for keyboard access."
      />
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
