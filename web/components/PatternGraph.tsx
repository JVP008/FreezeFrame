"use client";

import cytoscape from "cytoscape";
import { useEffect, useRef } from "react";
import { Maximize, Minus, Plus } from "lucide-react";
import type { NetworkPattern } from "../lib/patterns";

export type PatternGraphProps = {
  pattern: NetworkPattern;
  dark: boolean;
  /** Compact mode renders a non-interactive thumbnail for library cards. */
  compact?: boolean;
  selectedEdgeId?: string;
  onSelectEdge?: (edgeId: string) => void;
};

function buildElements(pattern: NetworkPattern, compact: boolean) {
  return [
    ...pattern.nodes.map((node) => {
      const displayLabel = compact ? node.id : node.label;
      const width = Math.max(
        compact ? 42 : 52,
        Math.min(compact ? 84 : 132, 18 + displayLabel.length * (compact ? 8.5 : 9.5)),
      );
      return {
        position: { x: node.x, y: node.y },
        classes: node.role,
        data: {
          id: `n:${node.id}`,
          label: displayLabel,
          w: width,
        },
      };
    }),
    ...pattern.edges.map((edge) => ({
      classes: edge.style,
      data: {
        id: `e:${edge.id}`,
        ref: edge.id,
        source: `n:${edge.source}`,
        target: `n:${edge.target}`,
        label: compact ? edge.id : `${edge.id} · ${edge.amountLabel}`,
        curveDistance: edge.curveDistance ?? 120,
      },
    })),
  ];
}

/**
 * Reusable Cytoscape.js directed graph for illustrative network patterns.
 * Matches FreezeFrame's Network.tsx visual language (round-rectangle nodes,
 * directional arrowheads, light/dark surface tokens, zoom/fit controls).
 */
export function PatternGraph({
  pattern,
  dark,
  compact = false,
  selectedEdgeId = "",
  onSelectEdge,
}: PatternGraphProps) {
  const holder = useRef<HTMLDivElement>(null);
  const graph = useRef<cytoscape.Core | null>(null);
  const padding = compact ? 18 : 34;

  const fit = () => graph.current?.fit(undefined, padding);

  function zoom(factor: number) {
    const cy = graph.current;
    if (!cy) return;
    cy.zoom({
      level: cy.zoom() * factor,
      renderedPosition: { x: cy.width() / 2, y: cy.height() / 2 },
    });
  }

  useEffect(() => {
    const container = holder.current;
    if (!container) return;

    const surface = dark ? "#15241f" : "#f8fbfa";
    const muted = dark ? "#8da39c" : "#829993";
    const ink = dark ? "#dbe8e3" : "#364a46";
    const green = dark ? "#41d49d" : "#00805e";
    const amber = dark ? "#d99b38" : "#c68732";

    const cy = cytoscape({
      container,
      elements: buildElements(pattern, compact),
      layout: { name: "preset", fit: true, padding },
      minZoom: 0.15,
      maxZoom: 2.5,
      autounselectify: true,
      autoungrabify: true,
      boxSelectionEnabled: false,
      userZoomingEnabled: false,
      userPanningEnabled: !compact,
      style: [
        {
          selector: "node",
          style: {
            label: "data(label)",
            shape: "round-rectangle",
            "text-valign": "center",
            "text-halign": "center",
            width: "data(w)",
            height: compact ? 34 : 46,
            "background-color": dark ? "#243932" : "#ffffff",
            "border-color": dark ? "#506d64" : "#bacdc7",
            "border-width": 1.6,
            color: ink,
            "font-family": '"Inter Variable", system-ui, -apple-system, sans-serif',
            "font-size": compact ? 13 : 14,
            "font-weight": 600,
          },
        },
        {
          selector: "node.relay, node.hub",
          style: {
            "background-color": "#103b33",
            "border-color": "#289d7d",
            "border-width": 2.2,
            "underlay-color": "#20bb8d",
            "underlay-opacity": 0.12,
            "underlay-padding": compact ? 4 : 6,
            "underlay-shape": "round-rectangle",
            color: "#ffffff",
          },
        },
        {
          selector: "node.recipient",
          style: {
            "background-color": dark ? "#2e4740" : "#dbf3ea",
            "border-color": "#76bba4",
            color: dark ? "#eaf5f1" : "#123b31",
          },
        },
        {
          selector: "node.exit",
          style: {
            "border-style": "dashed",
            "border-color": amber,
            "background-color": dark ? "#2c2618" : "#fffaf0",
            color: dark ? "#f3c675" : "#7c4b10",
          },
        },
        {
          selector: "edge",
          style: {
            label: compact ? "" : "data(label)",
            width: compact ? 1.8 : 2.1,
            "curve-style": "bezier",
            "target-arrow-shape": "triangle",
            "target-arrow-color": muted,
            "line-color": muted,
            "arrow-scale": compact ? 0.95 : 1.15,
            "text-background-color": surface,
            "text-background-opacity": 1,
            "text-background-padding": "4px",
            "text-background-shape": "roundrectangle",
            "font-family": '"Inter Variable", system-ui, -apple-system, sans-serif',
            "font-size": 12,
            "font-weight": 500,
            color: ink,
            "text-rotation": "autorotate",
          },
        },
        {
          selector: "edge.highlighted",
          style: {
            "line-color": green,
            "target-arrow-color": green,
            color: green,
            width: compact ? 2.2 : 2.8,
          },
        },
        {
          selector: "edge.later",
          style: {
            "line-style": "dashed",
            "line-color": amber,
            "target-arrow-color": amber,
            color: amber,
          },
        },
        {
          selector: "edge.return",
          style: {
            "curve-style": "unbundled-bezier",
            "control-point-distances": "data(curveDistance)",
            "control-point-weights": [0.5],
            "line-style": "dashed",
            "line-color": amber,
            "target-arrow-color": amber,
            color: amber,
          },
        },
        {
          selector: "edge.focus",
          style: {
            "line-color": green,
            "target-arrow-color": green,
            color: green,
            width: 4,
            "z-index": 10,
          },
        },
      ],
    });

    graph.current = cy;

    if (!compact && onSelectEdge) {
      cy.on("tap", "edge", (event) => {
        const ref = event.target.data("ref");
        if (typeof ref === "string") onSelectEdge(ref);
      });
    }

    const resize = new ResizeObserver(() => {
      cy.resize();
      cy.fit(undefined, padding);
    });
    resize.observe(container);

    return () => {
      resize.disconnect();
      cy.destroy();
      graph.current = null;
    };
  }, [pattern, dark, compact, padding, onSelectEdge]);

  useEffect(() => {
    const cy = graph.current;
    if (!cy || compact) return;
    cy.edges().removeClass("focus");
    if (selectedEdgeId) {
      cy.getElementById(`e:${selectedEdgeId}`).addClass("focus");
    }
  }, [pattern, dark, compact, selectedEdgeId]);

  if (compact) {
    return (
      <div className="ffp-thumb-canvas" aria-hidden="true">
        <div ref={holder} className="ffp-cy-host" />
      </div>
    );
  }

  return (
    <div className="ffp-detail-canvas">
      <div
        ref={holder}
        className="ffp-cy-host"
        role="img"
        aria-label={`Illustrative directed network diagram for ${pattern.name}. Use the transaction flow list for keyboard selection.`}
      />
      <div className="ffp-zoom" aria-label="Graph zoom controls">
        <button type="button" aria-label="Zoom in" onClick={() => zoom(1.2)}>
          <Plus size={16} aria-hidden="true" />
        </button>
        <button type="button" aria-label="Zoom out" onClick={() => zoom(1 / 1.2)}>
          <Minus size={16} aria-hidden="true" />
        </button>
        <button type="button" aria-label="Fit graph" onClick={fit}>
          <Maximize size={16} aria-hidden="true" />
        </button>
      </div>
      <div className="ffp-legend" aria-hidden="true">
        <span>
          <i className="ffp-swatch ffp-swatch-relay" />
          Hub / relay
        </span>
        <span>
          <i className="ffp-swatch ffp-swatch-edge" />
          Highlighted hop
        </span>
        <span>
          <i className="ffp-swatch ffp-swatch-later" />
          Return / later exit
        </span>
      </div>
    </div>
  );
}
