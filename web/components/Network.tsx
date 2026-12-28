import cytoscape from "cytoscape";
import { useEffect, useRef } from "react";
import type { Snapshot } from "../lib/case";

export function Network({ data, selected, choose }: {
  data: Snapshot; selected: string; choose: (id: string) => void;
}) {
  const container = useRef<HTMLDivElement>(null);
  const graph = useRef<cytoscape.Core | null>(null);
  useEffect(() => {
    const cy = cytoscape({
      container: container.current!,
      elements: [
        ...data.nodes.map(({id}) => ({ data: { id } })),
        ...data.transfers.map(t => ({data: {
          id: t.transfer_id, source: t.sender_id, target: t.receiver_id,
        }})),
      ],
      layout: { name: "breadthfirst", directed: true, padding: 32, spacingFactor: 1.1 },
      style: [
        {selector:"node", style:{label:"data(id)", "text-valign":"center", color:"#fff",
          "background-color":"#26415b", width:42, height:42, "font-size":14}},
        {selector:"edge", style:{label:"data(id)", "curve-style":"bezier",
          "line-color":"#a5b6c7", "target-arrow-color":"#a5b6c7", "target-arrow-shape":"triangle",
          "text-background-opacity":1,"text-background-color":"#fff", "font-size":12}},
        {selector:".focus", style:{"line-color":"#008572","target-arrow-color":"#008572",
          "background-color":"#008572",width:4,color:"#006956"}},
      ],
    });
    graph.current = cy;
    cy.on("tap","edge", e => choose(e.target.id()));
    const resize = new ResizeObserver(() => {cy.resize(); cy.fit(undefined, 32);});
    resize.observe(container.current!);
    return () => { resize.disconnect(); cy.destroy(); graph.current = null; };
  }, [data, choose]);
  useEffect(() => {
    graph.current?.edges().removeClass("focus");
    graph.current?.getElementById(selected).addClass("focus");
  }, [selected]);
  return <div ref={container} className="graph" aria-label="Transfer network" />;
}
