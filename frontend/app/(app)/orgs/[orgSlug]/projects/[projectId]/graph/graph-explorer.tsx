"use client";

import {
  Background,
  Controls,
  Handle,
  MiniMap,
  Position,
  ReactFlow,
  type Edge,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import Link from "next/link";
import { useMemo, useState } from "react";
import { StatusPill } from "@/components/ui/status-pill";
import { useDatasources } from "@/hooks/useCatalog";
import { useProjectGraph } from "@/hooks/useGraph";
import { layoutGraph } from "@/lib/graph/layout";
import { cn } from "@/lib/utils/cn";
import type { GraphEdge, GraphEdgeKind, GraphNode, GraphNodeKind } from "@/types/graph";

const KIND_META: Record<GraphNodeKind, { label: string; singular: string; color: string }> = {
  datasource: { label: "Data sources", singular: "Data source", color: "#11567f" },
  table: { label: "Tables", singular: "Table", color: "#2563eb" },
  kpi: { label: "KPIs", singular: "KPI", color: "#d97706" },
  query: { label: "SQL queries", singular: "SQL query", color: "#7c3aed" },
  insight: { label: "Insights", singular: "Insight", color: "#059669" },
};

const ALL_KINDS: GraphNodeKind[] = ["datasource", "table", "kpi", "query", "insight"];

const EDGE_LABELS: Record<GraphEdgeKind, string> = {
  contains: "contains",
  relation: "relation",
  measures: "measured by",
  reads: "read by",
  describes: "described by",
};

const DOC_STATUS_LABEL = { not_started: "Not started", draft: "Draft", ready: "Ready" } as const;

type GraphNodeData = { node: GraphNode };

function GraphNodeCard({ data, selected }: NodeProps<Node<GraphNodeData>>) {
  const node = data.node;
  const meta = KIND_META[node.kind];
  const subtitle =
    node.kind === "table"
      ? node.profiled
        ? `${(node.row_count ?? 0).toLocaleString()} rows`
        : "not profiled"
      : node.kind === "query"
        ? node.datasource
        : node.kind === "kpi"
          ? node.status
          : node.kind === "insight"
            ? node.insight_kind.replace(/_/g, " ")
            : node.db_type;
  return (
    <div
      className={cn(
        "w-[190px] rounded-lg border bg-background px-2.5 py-1.5 text-left shadow-sm",
        selected && "ring-2 ring-primary"
      )}
      style={{ borderColor: meta.color, borderLeftWidth: 4 }}
    >
      <Handle type="target" position={Position.Left} className="!h-1.5 !w-1.5 !border-0 !bg-border" />
      <p className="truncate text-xs font-semibold text-foreground" title={node.label}>
        {node.label}
      </p>
      <p className="truncate text-[10.5px] capitalize text-muted-foreground">{subtitle}</p>
      <Handle type="source" position={Position.Right} className="!h-1.5 !w-1.5 !border-0 !bg-border" />
    </div>
  );
}

const nodeTypes = { graphNode: GraphNodeCard };

function edgeStyle(edge: GraphEdge): Partial<Edge> {
  switch (edge.kind) {
    case "relation":
      return {
        style: { stroke: KIND_META.table.color, strokeDasharray: edge.validated ? undefined : "5 4" },
        label: `${edge.from_column} → ${edge.to_column}`,
        labelStyle: { fontSize: 10 },
      };
    case "measures":
      return { style: { stroke: KIND_META.kpi.color } };
    case "reads":
      return { style: { stroke: KIND_META.query.color } };
    case "describes":
      return { style: { stroke: KIND_META.insight.color, strokeDasharray: "2 3" } };
    default:
      return { style: { stroke: "#94a3b8" } };
  }
}

/**
 * Knowledge Graph: datasources, tables, relations, KPIs, final SQL queries and
 * documentation insights as one picture. Assembled server-side from the
 * catalog (nothing is queried at the source); laid out client-side by a
 * deterministic band layout (`lib/graph/layout.ts`).
 */
export function GraphExplorer({ orgSlug, projectId }: { orgSlug: string; projectId: number }) {
  const [datasourceIds, setDatasourceIds] = useState<number[]>([]);
  const [kinds, setKinds] = useState<GraphNodeKind[]>(ALL_KINDS);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const { data: datasources } = useDatasources(projectId);
  // The server filters on kinds too, so the node cap is spent on what is shown.
  const requestedKinds = kinds.length === ALL_KINDS.length ? [] : kinds;
  const { data: graph, isLoading, error } = useProjectGraph(projectId, datasourceIds, requestedKinds);
  const base = `/orgs/${orgSlug}/projects/${projectId}`;

  // Layout depends on the graph only — selecting a node must not move anything.
  const positions = useMemo(() => (graph ? layoutGraph(graph.nodes, graph.edges) : {}), [graph]);
  const flowNodes = useMemo(
    () =>
      (graph?.nodes ?? []).map(
        (node): Node<GraphNodeData> => ({
          id: node.id,
          type: "graphNode",
          position: positions[node.id] ?? { x: 0, y: 0 },
          // Nodes are controlled without onNodesChange, so React Flow never
          // writes back their measured size — and the MiniMap skips nodes
          // without one. The card is a fixed 190px wide (GraphNodeCard).
          initialWidth: 190,
          initialHeight: 44,
          data: { node },
          selected: node.id === selectedId,
        })
      ),
    [graph, positions, selectedId]
  );
  const flowEdges = useMemo(
    () =>
      (graph?.edges ?? []).map(
        (edge): Edge => ({ id: edge.id, source: edge.source, target: edge.target, ...edgeStyle(edge) })
      ),
    [graph]
  );

  const selected = graph?.nodes.find((node) => node.id === selectedId) ?? null;

  const toggleDatasource = (id: number) =>
    setDatasourceIds((current) => (current.includes(id) ? current.filter((d) => d !== id) : [...current, id]));
  const toggleKind = (kind: GraphNodeKind) =>
    setKinds((current) => {
      if (current.includes(kind)) return current.length === 1 ? current : current.filter((k) => k !== kind);
      return ALL_KINDS.filter((k) => k === kind || current.includes(k));
    });

  return (
    <div className="flex h-full flex-1 flex-col gap-3 overflow-hidden p-4">
      <div>
        <h1 className="text-lg font-semibold text-foreground">Knowledge Graph</h1>
        <p className="text-sm text-muted-foreground">
          How your sources, tables, relations, KPIs, SQL queries and documented insights connect. Built from the
          catalog — nothing is queried at the source.
        </p>
      </div>

      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <div role="group" aria-label="Filter by node kind" className="flex flex-wrap items-center gap-1.5">
          {ALL_KINDS.map((kind) => (
            <button
              key={kind}
              type="button"
              aria-pressed={kinds.includes(kind)}
              onClick={() => toggleKind(kind)}
              className={cn(
                "flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-medium transition-colors",
                kinds.includes(kind) ? "border-border text-foreground" : "border-dashed border-border text-muted-foreground opacity-60"
              )}
            >
              <span aria-hidden="true" className="h-2.5 w-2.5 rounded-full" style={{ backgroundColor: KIND_META[kind].color }} />
              {KIND_META[kind].label}
            </button>
          ))}
        </div>
        {datasources && datasources.length > 1 && (
          <div role="group" aria-label="Filter by data source" className="flex flex-wrap items-center gap-1.5">
            <FilterChip label="All data sources" active={datasourceIds.length === 0} onClick={() => setDatasourceIds([])} />
            {datasources.map((datasource) => (
              <FilterChip
                key={datasource.id}
                label={datasource.name}
                active={datasourceIds.includes(datasource.id)}
                onClick={() => toggleDatasource(datasource.id)}
              />
            ))}
          </div>
        )}
      </div>

      {graph?.truncated && (
        <p role="status" className="rounded-lg border border-warning/30 bg-warning/10 px-3 py-2 text-xs text-warning">
          This graph is too large to show whole — only the first {graph.nodes.length} nodes are drawn. Narrow it with
          the data source or kind filters.
        </p>
      )}

      {isLoading ? (
        <p className="text-sm text-muted-foreground">Loading…</p>
      ) : error || !graph ? (
        <p className="text-sm text-error">{error instanceof Error ? error.message : "Failed to load the knowledge graph."}</p>
      ) : graph.nodes.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          Nothing to draw yet. Connect a data source and introspect it in{" "}
          <Link href={`${base}/catalog`} className="text-primary hover:underline">
            Schema Explorer
          </Link>{" "}
          — tables, relations, KPIs and queries appear here as they are added.
        </p>
      ) : (
        <div className="flex min-h-[420px] flex-1 gap-3 overflow-hidden">
          <div className="relative flex-1 overflow-hidden rounded-lg border border-border" data-testid="graph-canvas">
            <ReactFlow
              nodes={flowNodes}
              edges={flowEdges}
              nodeTypes={nodeTypes}
              onNodeClick={(_, node) => setSelectedId(node.id)}
              onPaneClick={() => setSelectedId(null)}
              nodesConnectable={false}
              nodesDraggable={false}
              edgesFocusable={false}
              fitView
              minZoom={0.1}
              proOptions={{ hideAttribution: true }}
            >
              <Background />
              <Controls showInteractive={false} />
              <MiniMap
                pannable
                zoomable
                nodeColor={(node) => KIND_META[(node.data as GraphNodeData).node.kind].color}
              />
            </ReactFlow>
          </div>
          {selected && (
            <NodeDetails
              node={selected}
              graph={graph}
              base={base}
              onSelect={setSelectedId}
              onClose={() => setSelectedId(null)}
            />
          )}
        </div>
      )}
    </div>
  );
}

function NodeDetails({
  node,
  graph,
  base,
  onSelect,
  onClose,
}: {
  node: GraphNode;
  graph: { nodes: GraphNode[]; edges: GraphEdge[] };
  base: string;
  onSelect: (id: string) => void;
  onClose: () => void;
}) {
  const byId = new Map(graph.nodes.map((n) => [n.id, n]));
  const links = graph.edges
    .filter((edge) => edge.source === node.id || edge.target === node.id)
    .map((edge) => {
      const otherId = edge.source === node.id ? edge.target : edge.source;
      return { edge, other: byId.get(otherId) };
    })
    .filter((link): link is { edge: GraphEdge; other: GraphNode } => link.other !== undefined);

  return (
    <aside
      aria-label="Node details"
      className="w-80 shrink-0 space-y-3 overflow-y-auto rounded-lg border border-border p-3 text-sm"
    >
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="text-[11px] font-semibold uppercase tracking-wide" style={{ color: KIND_META[node.kind].color }}>
            {KIND_META[node.kind].singular}
          </p>
          <h2 className="break-words font-semibold text-foreground">{node.label}</h2>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close details"
          className="rounded-md px-1.5 text-muted-foreground hover:bg-border hover:text-foreground"
        >
          ×
        </button>
      </div>

      <NodeFacts node={node} />

      <NodeLink node={node} base={base} />

      {links.length > 0 && (
        <div className="space-y-1">
          <p className="text-xs font-semibold text-muted-foreground">Connected ({links.length})</p>
          <ul className="space-y-1">
            {links.map(({ edge, other }) => (
              <li key={edge.id}>
                <button
                  type="button"
                  onClick={() => onSelect(other.id)}
                  className="w-full truncate rounded-md px-1.5 py-1 text-left text-xs hover:bg-border"
                  title={other.label}
                >
                  <span className="text-muted-foreground">{EDGE_LABELS[edge.kind]} · </span>
                  {edge.kind === "relation" && (
                    <span className="text-muted-foreground">
                      {edge.from_column} → {edge.to_column}
                      {edge.validated ? "" : " (unvalidated)"} ·{" "}
                    </span>
                  )}
                  {edge.kind === "measures" && (
                    <span className="text-muted-foreground">{edge.columns.join(", ")} · </span>
                  )}
                  <span className="text-foreground">{other.label}</span>
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </aside>
  );
}

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex justify-between gap-2 text-xs">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="text-right text-foreground">{children}</dd>
    </div>
  );
}

function NodeFacts({ node }: { node: GraphNode }) {
  switch (node.kind) {
    case "datasource":
      return (
        <dl className="space-y-1">
          <Fact label="Type">{node.db_type}</Fact>
        </dl>
      );
    case "table":
      return (
        <dl className="space-y-1">
          <Fact label="Data source">{node.datasource}</Fact>
          <Fact label="Rows">{node.profiled ? (node.row_count ?? 0).toLocaleString() : "Not profiled"}</Fact>
          <Fact label="Columns">{node.column_count}</Fact>
          <Fact label="Documentation">{DOC_STATUS_LABEL[node.documentation_status]}</Fact>
        </dl>
      );
    case "kpi":
      return (
        <dl className="space-y-1">
          <Fact label="Status">
            <StatusPill tone={node.status === "validated" ? "success" : "warning"}>{node.status}</StatusPill>
          </Fact>
        </dl>
      );
    case "query":
      return (
        <dl className="space-y-1">
          <Fact label="Data source">{node.datasource}</Fact>
          {node.unresolved.length > 0 && <Fact label="Not in catalog">{node.unresolved.join(", ")}</Fact>}
          {node.ambiguous.length > 0 && <Fact label="Ambiguous">{node.ambiguous.join(", ")}</Fact>}
        </dl>
      );
    case "insight":
      return (
        <div className="space-y-2">
          <p className="text-xs text-foreground">{node.statement}</p>
          <dl className="space-y-1">
            <Fact label="Kind">{node.insight_kind.replace(/_/g, " ")}</Fact>
            <Fact label="Status">
              <StatusPill tone={node.status === "accepted" ? "success" : "warning"}>{node.status}</StatusPill>
            </Fact>
            {node.column && <Fact label="Column">{node.column}</Fact>}
            <Fact label="Document">{node.document}</Fact>
          </dl>
        </div>
      );
  }
}

function NodeLink({ node, base }: { node: GraphNode; base: string }) {
  const link =
    node.kind === "table"
      ? { href: `${base}/catalog?openTable=${node.ref_id}`, label: "Open in Schema Explorer" }
      : node.kind === "datasource"
        ? { href: `${base}/catalog?openDatasource=${node.ref_id}`, label: "Open in Schema Explorer" }
        : node.kind === "kpi"
          ? { href: `${base}/kpis?openKpi=${node.ref_id}`, label: "Open in Business Rules & KPIs" }
          : node.kind === "query"
            ? { href: `${base}/sqldev?openQueryExec=${node.ref_id}`, label: "Open in SQL Intelligence" }
            : null;
  if (!link) return null;
  return (
    <Link href={link.href} className="inline-block text-xs font-medium text-primary hover:underline">
      {link.label} →
    </Link>
  );
}

function FilterChip({ label, active, onClick }: { label: string; active: boolean; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={active}
      className={cn(
        "rounded-full border px-3 py-1 text-xs font-medium transition-colors",
        active ? "border-primary bg-primary/10 text-primary" : "border-border text-muted-foreground hover:text-foreground"
      )}
    >
      {label}
    </button>
  );
}
