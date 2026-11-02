import type { GraphEdge, GraphNode, GraphNodeKind } from "@/types/graph";

/**
 * Deterministic layout for the Knowledge Graph — no layout library, no
 * randomness: the same graph always lands in the same place, so a refetch or a
 * filter toggle never reshuffles what the user was looking at.
 *
 * One vertical band per node kind, left to right: datasources, tables, then
 * what points at tables (KPIs, queries, insights). Tables are listed datasource
 * by datasource, so each datasource sits beside its own tables; a band wraps
 * into extra columns past `maxRows`. Datasources are centred on their tables,
 * and KPIs, queries and insights are ordered by the position of the first
 * table they link to (a barycentric pass), which keeps most edges short and
 * uncrossed.
 */

export type Point = { x: number; y: number };

export type LayoutOptions = {
  columnWidth?: number;
  rowHeight?: number;
  /** Rows per column before a band wraps into another column. */
  maxRows?: number;
  /** Horizontal gap between two bands. */
  bandGap?: number;
};

export const BAND_ORDER: GraphNodeKind[] = ["datasource", "table", "kpi", "query", "insight"];

const DEFAULTS: Required<LayoutOptions> = { columnWidth: 240, rowHeight: 64, maxRows: 18, bandGap: 120 };

function compareText(a: string, b: string): number {
  return a.localeCompare(b, undefined, { numeric: true, sensitivity: "base" });
}

export function layoutGraph(
  nodes: GraphNode[],
  edges: GraphEdge[],
  options: LayoutOptions = {}
): Record<string, Point> {
  const { columnWidth, rowHeight, maxRows, bandGap } = { ...DEFAULTS, ...options };
  const positions: Record<string, Point> = {};
  const byKind = new Map<GraphNodeKind, GraphNode[]>(BAND_ORDER.map((kind) => [kind, []]));
  for (const node of nodes) byKind.get(node.kind)?.push(node);

  // Neighbours by id — what each node is linked to, in either direction.
  const neighbours = new Map<string, string[]>();
  for (const edge of edges) {
    if (!neighbours.has(edge.source)) neighbours.set(edge.source, []);
    if (!neighbours.has(edge.target)) neighbours.set(edge.target, []);
    neighbours.get(edge.source)!.push(edge.target);
    neighbours.get(edge.target)!.push(edge.source);
  }

  const datasourceOrder = new Map<number, number>();
  (byKind.get("datasource") ?? [])
    .slice()
    .sort((a, b) => compareText(a.label, b.label) || a.ref_id - b.ref_id)
    .forEach((ds, index) => datasourceOrder.set(ds.ref_id, index));

  let bandX = 0;
  const placeBand = (ordered: GraphNode[]) => {
    if (ordered.length === 0) return;
    ordered.forEach((node, index) => {
      const column = Math.floor(index / maxRows);
      const row = index % maxRows;
      positions[node.id] = { x: bandX + column * columnWidth, y: row * rowHeight };
    });
    const columns = Math.ceil(ordered.length / maxRows);
    bandX += columns * columnWidth + bandGap;
  };

  // Tables first (they are the backbone everything else is ordered against),
  // then datasources are slotted into the band reserved on their left.
  const datasources = byKind.get("datasource") ?? [];
  const datasourceBandX = bandX;
  if (datasources.length > 0) bandX += columnWidth + bandGap;

  const tables = (byKind.get("table") ?? []).slice().sort((a, b) => {
    const dsA = "datasource_id" in a ? (datasourceOrder.get(a.datasource_id) ?? Number.MAX_SAFE_INTEGER) : 0;
    const dsB = "datasource_id" in b ? (datasourceOrder.get(b.datasource_id) ?? Number.MAX_SAFE_INTEGER) : 0;
    return dsA - dsB || compareText(a.label, b.label) || a.ref_id - b.ref_id;
  });
  placeBand(tables);

  // Datasources: centred on their tables' rows, pushed down to never overlap.
  const orderedDatasources = datasources
    .map((ds) => {
      const ys = (neighbours.get(ds.id) ?? []).map((id) => positions[id]?.y).filter((y): y is number => y !== undefined);
      const centre = ys.length > 0 ? (Math.min(...ys) + Math.max(...ys)) / 2 : Number.POSITIVE_INFINITY;
      return { ds, centre };
    })
    .sort(
      (a, b) =>
        a.centre - b.centre ||
        (datasourceOrder.get(a.ds.ref_id) ?? 0) - (datasourceOrder.get(b.ds.ref_id) ?? 0)
    );
  let nextFreeY = 0;
  for (const { ds, centre } of orderedDatasources) {
    const y = Number.isFinite(centre) ? Math.max(centre, nextFreeY) : nextFreeY;
    positions[ds.id] = { x: datasourceBandX, y };
    nextFreeY = y + rowHeight;
  }

  // Everything that points at tables: ordered by the first table it touches.
  const anchor = (node: GraphNode) => {
    const ys = (neighbours.get(node.id) ?? [])
      .map((id) => positions[id]?.y)
      .filter((y): y is number => y !== undefined);
    return ys.length > 0 ? Math.min(...ys) : Number.POSITIVE_INFINITY;
  };
  for (const kind of ["kpi", "query", "insight"] as const) {
    const band = (byKind.get(kind) ?? [])
      .map((node) => ({ node, anchor: anchor(node) }))
      .sort((a, b) => a.anchor - b.anchor || compareText(a.node.label, b.node.label) || a.node.ref_id - b.node.ref_id)
      .map(({ node }) => node);
    placeBand(band);
  }

  return positions;
}
