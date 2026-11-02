import { describe, expect, it } from "vitest";
import type { GraphEdge, GraphNode } from "@/types/graph";
import { layoutGraph } from "./layout";

function ds(id: number, label: string): GraphNode {
  return { id: `datasource:${id}`, kind: "datasource", ref_id: id, label, datasource_id: id, db_type: "postgresql", source_kind: "sql" };
}

function table(id: number, label: string, datasourceId: number): GraphNode {
  return {
    id: `table:${id}`,
    kind: "table",
    ref_id: id,
    label,
    datasource_id: datasourceId,
    datasource: `ds${datasourceId}`,
    row_count: null,
    profiled: false,
    column_count: 0,
    documentation_status: "not_started",
  };
}

function kpi(id: number, label: string): GraphNode {
  return { id: `kpi:${id}`, kind: "kpi", ref_id: id, label, status: "validated" };
}

function contains(dsId: number, tableId: number): GraphEdge {
  return { id: `contains:${dsId}:${tableId}`, kind: "contains", source: `datasource:${dsId}`, target: `table:${tableId}` };
}

function measures(kpiId: number, tableId: number): GraphEdge {
  return {
    id: `measures:${kpiId}:${tableId}`,
    kind: "measures",
    source: `kpi:${kpiId}`,
    target: `table:${tableId}`,
    columns: [],
    roles: [],
  };
}

const OPTIONS = { columnWidth: 100, rowHeight: 10, maxRows: 3, bandGap: 50 };

describe("layoutGraph", () => {
  const nodes = [kpi(1, "Revenue"), table(12, "b.orders", 2), table(11, "a.customers", 1), ds(2, "Sales"), ds(1, "CRM"), kpi(2, "Churn")];
  const edges = [contains(1, 11), contains(2, 12), measures(1, 12), measures(2, 11)];

  it("places every node", () => {
    const positions = layoutGraph(nodes, edges, OPTIONS);
    expect(Object.keys(positions).sort()).toEqual(nodes.map((n) => n.id).sort());
  });

  it("is deterministic regardless of input order", () => {
    const a = layoutGraph(nodes, edges, OPTIONS);
    const b = layoutGraph([...nodes].reverse(), [...edges].reverse(), OPTIONS);
    expect(b).toEqual(a);
  });

  it("lays kinds out in bands, left to right", () => {
    const p = layoutGraph(nodes, edges, OPTIONS);
    expect(p["datasource:1"].x).toBe(0);
    expect(p["table:11"].x).toBe(150);
    expect(p["kpi:1"].x).toBe(300);
    expect(p["kpi:1"].x).toBeGreaterThan(p["table:11"].x);
  });

  it("groups tables by datasource and centres each datasource on its tables", () => {
    const p = layoutGraph(nodes, edges, OPTIONS);
    // CRM sorts before Sales, so its table comes first.
    expect(p["table:11"].y).toBe(0);
    expect(p["table:12"].y).toBe(10);
    expect(p["datasource:1"].y).toBe(p["table:11"].y);
    expect(p["datasource:2"].y).toBe(p["table:12"].y);
  });

  it("orders KPIs by the table they point at", () => {
    const p = layoutGraph(nodes, edges, OPTIONS);
    // Churn measures the first table, Revenue the second.
    expect(p["kpi:2"].y).toBeLessThan(p["kpi:1"].y);
  });

  it("wraps a band into another column past maxRows", () => {
    const many = [1, 2, 3, 4].map((i) => table(i, `t${i}`, 9));
    const p = layoutGraph(many, [], OPTIONS);
    expect(p["table:1"]).toEqual({ x: 0, y: 0 });
    expect(p["table:3"]).toEqual({ x: 0, y: 20 });
    expect(p["table:4"]).toEqual({ x: 100, y: 0 });
  });

  it("never stacks two datasources on the same row", () => {
    const p = layoutGraph([ds(1, "A"), ds(2, "B")], [], OPTIONS);
    expect(p["datasource:1"].y).not.toBe(p["datasource:2"].y);
  });

  it("returns nothing for an empty graph", () => {
    expect(layoutGraph([], [])).toEqual({});
  });
});
