import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ProjectGraph } from "@/types/graph";
import { GraphExplorer } from "./graph-explorer";

const mockUseProjectGraph = vi.fn();
const mockUseDatasources = vi.fn();

vi.mock("@/hooks/useGraph", () => ({
  useProjectGraph: (...args: unknown[]) => mockUseProjectGraph(...args),
}));
vi.mock("@/hooks/useCatalog", () => ({
  useDatasources: (...args: unknown[]) => mockUseDatasources(...args),
}));

// The canvas itself is @xyflow/react's job; jsdom has no layout, so it is
// replaced by a plain list that still routes node clicks the same way.
vi.mock("@xyflow/react", () => ({
  ReactFlow: ({
    nodes,
    edges,
    onNodeClick,
    children,
  }: {
    nodes: { id: string; data: { node: { label: string } } }[];
    edges: { id: string }[];
    onNodeClick: (event: unknown, node: unknown) => void;
    children: React.ReactNode;
  }) => (
    <div data-testid="flow" data-edge-count={edges.length}>
      {nodes.map((node) => (
        <button key={node.id} type="button" data-testid={`node-${node.id}`} onClick={(e) => onNodeClick(e, node)}>
          {node.data.node.label}
        </button>
      ))}
      {children}
    </div>
  ),
  Background: () => null,
  Controls: () => <div data-testid="controls" />,
  MiniMap: () => <div data-testid="minimap" />,
  Handle: () => null,
  Position: { Left: "left", Right: "right" },
}));

const GRAPH: ProjectGraph = {
  truncated: false,
  nodes: [
    { id: "datasource:1", kind: "datasource", ref_id: 1, label: "ERP", datasource_id: 1, db_type: "postgresql", source_kind: "sql" },
    {
      id: "table:11",
      kind: "table",
      ref_id: 11,
      label: "dbo.invoices",
      datasource_id: 1,
      datasource: "ERP",
      row_count: 1200,
      profiled: true,
      column_count: 8,
      documentation_status: "draft",
    },
    {
      id: "table:12",
      kind: "table",
      ref_id: 12,
      label: "dbo.customers",
      datasource_id: 1,
      datasource: "ERP",
      row_count: null,
      profiled: false,
      column_count: 3,
      documentation_status: "not_started",
    },
    { id: "kpi:7", kind: "kpi", ref_id: 7, label: "Gross Margin", status: "validated" },
    {
      id: "query:42",
      kind: "query",
      ref_id: 42,
      label: "Query 3",
      datasource_id: 1,
      datasource: "ERP",
      unresolved: ["tmp_staging"],
      ambiguous: [],
    },
    {
      id: "insight:5",
      kind: "insight",
      ref_id: 5,
      label: "Invoices are never deleted.",
      insight_kind: "business_rule",
      status: "accepted",
      statement: "Invoices are never deleted.",
      column: null,
      document: "Spec",
      datasource_id: 1,
    },
  ],
  edges: [
    { id: "contains:1:11", kind: "contains", source: "datasource:1", target: "table:11" },
    { id: "contains:1:12", kind: "contains", source: "datasource:1", target: "table:12" },
    {
      id: "relation:3",
      kind: "relation",
      source: "table:11",
      target: "table:12",
      relation_id: 3,
      validated: false,
      relation_type: "many_to_one",
      from_column: "customer_id",
      to_column: "id",
    },
    { id: "measures:7:11", kind: "measures", source: "kpi:7", target: "table:11", columns: ["amount"], roles: ["numerator"] },
    { id: "reads:42:11", kind: "reads", source: "query:42", target: "table:11" },
    { id: "describes:5:11", kind: "describes", source: "insight:5", target: "table:11" },
  ],
};

function renderExplorer() {
  return render(<GraphExplorer orgSlug="acme" projectId={1} />);
}

describe("GraphExplorer", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockUseProjectGraph.mockReturnValue({ data: GRAPH, isLoading: false, error: null });
    mockUseDatasources.mockReturnValue({
      data: [
        { id: 1, name: "ERP" },
        { id: 2, name: "CRM" },
      ],
    });
  });

  it("draws every node and edge with minimap and controls", () => {
    renderExplorer();
    expect(screen.getByRole("heading", { name: "Knowledge Graph" })).toBeInTheDocument();
    for (const node of GRAPH.nodes) expect(screen.getByTestId(`node-${node.id}`)).toBeInTheDocument();
    expect(screen.getByTestId("flow")).toHaveAttribute("data-edge-count", "6");
    expect(screen.getByTestId("minimap")).toBeInTheDocument();
    expect(screen.getByTestId("controls")).toBeInTheDocument();
  });

  it("shows a legend that doubles as a kind filter", () => {
    renderExplorer();
    const kinds = screen.getByRole("group", { name: "Filter by node kind" });
    for (const label of ["Data sources", "Tables", "KPIs", "SQL queries", "Insights"]) {
      expect(within(kinds).getByRole("button", { name: label })).toHaveAttribute("aria-pressed", "true");
    }
    expect(mockUseProjectGraph).toHaveBeenLastCalledWith(1, [], []);

    fireEvent.click(within(kinds).getByRole("button", { name: "Insights" }));
    expect(within(kinds).getByRole("button", { name: "Insights" })).toHaveAttribute("aria-pressed", "false");
    expect(mockUseProjectGraph).toHaveBeenLastCalledWith(1, [], ["datasource", "table", "kpi", "query"]);
  });

  it("never lets the last kind be switched off", () => {
    renderExplorer();
    const kinds = screen.getByRole("group", { name: "Filter by node kind" });
    for (const label of ["Data sources", "KPIs", "SQL queries", "Insights", "Tables"]) {
      fireEvent.click(within(kinds).getByRole("button", { name: label }));
    }
    expect(within(kinds).getByRole("button", { name: "Tables" })).toHaveAttribute("aria-pressed", "true");
    expect(mockUseProjectGraph).toHaveBeenLastCalledWith(1, [], ["table"]);
  });

  it("filters by data source", () => {
    renderExplorer();
    const group = screen.getByRole("group", { name: "Filter by data source" });
    fireEvent.click(within(group).getByRole("button", { name: "CRM" }));
    expect(mockUseProjectGraph).toHaveBeenLastCalledWith(1, [2], []);
    fireEvent.click(within(group).getByRole("button", { name: "All data sources" }));
    expect(mockUseProjectGraph).toHaveBeenLastCalledWith(1, [], []);
  });

  it("opens a side panel with details and a deep link on node click", () => {
    renderExplorer();
    fireEvent.click(screen.getByTestId("node-table:11"));
    const panel = screen.getByRole("complementary", { name: "Node details" });
    expect(within(panel).getByRole("heading", { name: "dbo.invoices" })).toBeInTheDocument();
    expect(within(panel).getByText("1,200")).toBeInTheDocument();
    expect(within(panel).getByRole("link", { name: /Open in Schema Explorer/ })).toHaveAttribute(
      "href",
      "/orgs/acme/projects/1/catalog?openTable=11"
    );
    // Neighbours are listed, the relation with its columns and validation state.
    expect(within(panel).getByText(/customer_id → id \(unvalidated\)/)).toBeInTheDocument();
    expect(within(panel).getByText("Gross Margin")).toBeInTheDocument();
  });

  it("deep-links KPIs and queries to their screens", () => {
    renderExplorer();
    fireEvent.click(screen.getByTestId("node-kpi:7"));
    expect(screen.getByRole("link", { name: /Open in Business Rules & KPIs/ })).toHaveAttribute(
      "href",
      "/orgs/acme/projects/1/kpis?openKpi=7"
    );
    fireEvent.click(screen.getByTestId("node-query:42"));
    expect(screen.getByRole("link", { name: /Open in SQL Intelligence/ })).toHaveAttribute(
      "href",
      "/orgs/acme/projects/1/sqldev?openQueryExec=42"
    );
    expect(screen.getByText("tmp_staging")).toBeInTheDocument();
  });

  it("navigates to a neighbour from the panel and closes", () => {
    renderExplorer();
    fireEvent.click(screen.getByTestId("node-table:11"));
    const panel = screen.getByRole("complementary", { name: "Node details" });
    fireEvent.click(within(panel).getByRole("button", { name: /Invoices are never deleted/ }));
    expect(within(screen.getByRole("complementary")).getByText("Spec")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Close details" }));
    expect(screen.queryByRole("complementary")).not.toBeInTheDocument();
  });

  it("warns when the graph was truncated", () => {
    mockUseProjectGraph.mockReturnValue({ data: { ...GRAPH, truncated: true }, isLoading: false, error: null });
    renderExplorer();
    expect(screen.getByRole("status")).toHaveTextContent(/too large to show whole/);
  });

  it("explains an empty graph", () => {
    mockUseProjectGraph.mockReturnValue({ data: { nodes: [], edges: [], truncated: false }, isLoading: false, error: null });
    renderExplorer();
    expect(screen.getByText(/Nothing to draw yet/)).toBeInTheDocument();
  });

  it("surfaces a load error", () => {
    mockUseProjectGraph.mockReturnValue({ data: undefined, isLoading: false, error: new Error("boom") });
    renderExplorer();
    expect(screen.getByText("boom")).toBeInTheDocument();
  });
});
