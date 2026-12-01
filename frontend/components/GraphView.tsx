"use client";

import dagre from "@dagrejs/dagre";
import {
  Background,
  Controls,
  Handle,
  MarkerType,
  MiniMap,
  Position,
  ReactFlow,
  type Edge,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { memo, useMemo } from "react";
import type { GraphData, GraphNode } from "@/lib/api";

export type Mark = "changed" | "impacted" | "cited";

const W = 210;
const H = 52;

const MARK_STYLE: Record<Mark, { bg: string; border: string; edge: string }> = {
  changed: { bg: "#FEE2E2", border: "2px solid #B91C1C", edge: "#B91C1C" },
  impacted: { bg: "#FFEDD5", border: "2px dashed #C2410C", edge: "#C2410C" },
  cited: { bg: "#E0E7FF", border: "2px solid #4338CA", edge: "#4338CA" },
};

type NodeData = { node: GraphNode; mark?: Mark; dim: boolean; selected: boolean };

const GraphNodeView = memo(function GraphNodeView({ data }: NodeProps<Node<NodeData>>) {
  const { node, mark, dim, selected } = data;
  const style = mark ? MARK_STYLE[mark] : { bg: "#FFFFFF", border: node.neighbor ? "1.25px dashed #A1A1AA" : "1.25px solid #D4D4D8" };
  const sub =
    node.kind === "folder"
      ? `${node.files} files · ${node.in_degree} incoming`
      : `${node.dir || "(root)"} · ${node.in_degree} importer${node.in_degree === 1 ? "" : "s"}`;
  return (
    <div
      title={node.id}
      style={{
        width: W,
        height: H,
        background: style.bg,
        border: style.border,
        opacity: dim ? 0.55 : 1,
        boxShadow: selected ? "0 0 0 3px #4338CA" : "0 1px 2px rgba(0,0,0,0.06)",
      }}
      className="flex cursor-pointer flex-col justify-center rounded-[10px] px-2.5"
    >
      <Handle type="target" position={Position.Left} className="!h-1.5 !w-1.5 !border-0 !bg-zinc-400" />
      <span className="truncate font-mono text-[12.5px] font-semibold text-zinc-900">
        {node.kind === "folder" ? `${shortFolder(node.label)}/` : node.label}
      </span>
      <span className="truncate text-[11px] text-zinc-600">{sub}</span>
      <Handle type="source" position={Position.Right} className="!h-1.5 !w-1.5 !border-0 !bg-zinc-400" />
    </div>
  );
});

const nodeTypes = { graph: GraphNodeView };

function shortFolder(path: string) {
  const parts = path.split("/");
  return parts.length > 2 ? `…/${parts.slice(-2).join("/")}` : path;
}

function layout(data: GraphData): Record<string, { x: number; y: number }> {
  const g = new dagre.graphlib.Graph();
  g.setGraph({ rankdir: "LR", nodesep: 14, ranksep: 90, marginx: 10, marginy: 10 });
  g.setDefaultEdgeLabel(() => ({}));
  for (const n of data.nodes) g.setNode(n.id, { width: W, height: H });
  for (const e of data.edges) g.setEdge(e.source, e.target);
  dagre.layout(g);
  const out: Record<string, { x: number; y: number }> = {};
  for (const n of data.nodes) {
    const p = g.node(n.id);
    out[n.id] = { x: p.x - W / 2, y: p.y - H / 2 };
  }
  return out;
}

export function GraphView({
  data,
  marks,
  selected,
  onSelect,
}: {
  data: GraphData;
  marks: Record<string, Mark>;
  selected: string | null;
  onSelect: (node: GraphNode) => void;
}) {
  const positions = useMemo(() => layout(data), [data]);
  const anyMarks = Object.keys(marks).length > 0;

  const nodes: Node<NodeData>[] = useMemo(
    () =>
      data.nodes.map((n) => ({
        id: n.id,
        type: "graph",
        position: positions[n.id],
        data: { node: n, mark: marks[n.id], dim: anyMarks && !marks[n.id], selected: selected === n.id },
        draggable: true,
      })),
    [data, positions, marks, anyMarks, selected],
  );

  const edges: Edge[] = useMemo(
    () =>
      data.edges.map((e) => {
        const a = marks[e.source];
        const b = marks[e.target];
        const hot = a && b;
        const color = hot ? MARK_STYLE[b === "changed" ? a : b].edge : "#C4C4CC";
        return {
          id: `${e.source}->${e.target}`,
          source: e.source,
          target: e.target,
          style: {
            stroke: color,
            strokeWidth: hot ? 2.25 : e.weight ? Math.min(4, 1 + Math.log2(e.weight)) : 1.1,
            opacity: anyMarks && !hot ? 0.35 : 1,
          },
          markerEnd: { type: MarkerType.ArrowClosed, color, width: 14, height: 14 },
        };
      }),
    [data, marks, anyMarks],
  );

  return (
    <div className="h-[680px] w-full" aria-label="Dependency graph">
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        onNodeClick={(_, node) => onSelect((node.data as NodeData).node)}
        fitView
        fitViewOptions={{ padding: 0.12, minZoom: 0.6, maxZoom: 1.1 }}
        minZoom={0.1}
        proOptions={{ hideAttribution: true }}
        nodesConnectable={false}
      >
        <Background gap={24} color="#E4E4E7" />
        <Controls showInteractive={false} />
        {data.nodes.length > 25 && <MiniMap pannable zoomable nodeColor={(n) => (marks[n.id] ? MARK_STYLE[marks[n.id]].edge : "#D4D4D8")} />}
      </ReactFlow>
    </div>
  );
}
