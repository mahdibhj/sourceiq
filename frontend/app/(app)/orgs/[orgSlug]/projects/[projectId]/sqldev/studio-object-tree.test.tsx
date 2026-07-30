import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { DsColumn, DsTable, DsTableSummary } from "@/types/catalog";
import { StudioObjectTree } from "./studio-object-tree";

const mockUseTables = vi.fn();
const mockUseTable = vi.fn();
const mockUseQuickPreviewTable = vi.fn();

vi.mock("@/hooks/useCatalog", () => ({
  useTables: (...args: unknown[]) => mockUseTables(...args),
  useTable: (...args: unknown[]) => mockUseTable(...args),
  useQuickPreviewTable: (...args: unknown[]) => mockUseQuickPreviewTable(...args),
}));

function tableSummary(overrides: Partial<DsTableSummary> = {}): DsTableSummary {
  return {
    id: 1,
    datasource: 1,
    schema_name: "public",
    table_name: "orders",
    row_count: 10,
    is_documented: true,
    table_role: "transaction",
    documentation_status: "ready",
    api_source: null,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    ...overrides,
  };
}

function column(overrides: Partial<DsColumn> = {}): DsColumn {
  return {
    id: 1,
    ds_table: 1,
    name: "id",
    data_type: "integer",
    ordinal_position: 1,
    is_nullable: false,
    is_primary_key: true,
    description: "",
    description_source: "",
    ai_description: "",
    profiling_stats: null,
    null_percentage: null,
    distinct_percentage: null,
    value_domain: null,
    ...overrides,
  };
}

function fullTable(overrides: Partial<DsTable> = {}): DsTable {
  return {
    ...tableSummary(),
    description: "",
    description_source: "",
    ai_description: "",
    profiling_data: null,
    grain: "",
    business_entity: "",
    freshness: "unknown",
    is_append_only: false,
    readiness: { status: "ready" },
    columns: [column()],
    ...overrides,
  };
}

describe("StudioObjectTree", () => {
  const onInsert = vi.fn();

  beforeEach(() => {
    vi.clearAllMocks();
    mockUseTable.mockReturnValue({ data: undefined });
    mockUseQuickPreviewTable.mockReturnValue({ mutate: vi.fn(), data: undefined, isPending: false, error: null });
  });

  it("groups tables by schema and expands the only schema by default", () => {
    mockUseTables.mockReturnValue({
      data: [tableSummary({ id: 1, table_name: "orders" }), tableSummary({ id: 2, schema_name: "public", table_name: "customers" })],
      isLoading: false,
    });

    render(<StudioObjectTree datasourceId={1} datasourceName="Sales DB" dbTypeCode="postgresql" onInsert={onInsert} />);

    expect(screen.getByText("public")).toBeInTheDocument();
    expect(screen.getByText("orders")).toBeInTheDocument();
    expect(screen.getByText("customers")).toBeInTheDocument();
  });

  it("double-clicking a table inserts its schema-qualified name", () => {
    mockUseTables.mockReturnValue({ data: [tableSummary()], isLoading: false });
    render(<StudioObjectTree datasourceId={1} datasourceName="Sales DB" dbTypeCode="postgresql" onInsert={onInsert} />);

    fireEvent.doubleClick(screen.getByText("orders"));

    expect(onInsert).toHaveBeenCalledWith("public.orders");
  });

  it("expanding a table lazily loads and shows its columns; double-click inserts just the column name", () => {
    mockUseTables.mockReturnValue({ data: [tableSummary()], isLoading: false });
    mockUseTable.mockReturnValue({ data: fullTable() });
    render(<StudioObjectTree datasourceId={1} datasourceName="Sales DB" dbTypeCode="postgresql" onInsert={onInsert} />);

    fireEvent.click(screen.getByRole("button", { name: "Expand columns" }));

    expect(screen.getByText("id")).toBeInTheDocument();
    fireEvent.doubleClick(screen.getByText("id"));
    expect(onInsert).toHaveBeenCalledWith("id");
  });

  it("does not fetch column detail until the table is expanded", () => {
    mockUseTables.mockReturnValue({ data: [tableSummary()], isLoading: false });
    render(<StudioObjectTree datasourceId={1} datasourceName="Sales DB" dbTypeCode="postgresql" onInsert={onInsert} />);

    expect(mockUseTable).toHaveBeenCalledWith(null);
  });

  it("right-clicking a table shows a context menu; 'Select top 100 rows' runs the quick preview and opens the modal", async () => {
    mockUseTables.mockReturnValue({ data: [tableSummary()], isLoading: false });
    const mutate = vi.fn();
    mockUseQuickPreviewTable.mockReturnValue({
      mutate,
      data: { columns: ["id"], rows: [[1]], row_count: 1, truncated: false },
      isPending: false,
      error: null,
    });
    render(<StudioObjectTree datasourceId={1} datasourceName="Sales DB" dbTypeCode="postgresql" onInsert={onInsert} />);

    fireEvent.contextMenu(screen.getByText("orders"));
    const menuItem = screen.getByRole("menuitem", { name: "Select top 100 rows" });
    fireEvent.click(menuItem);

    expect(mutate).toHaveBeenCalledWith(1);
    await waitFor(() => expect(screen.getByText("Top 100 rows — public.orders")).toBeInTheDocument());
  });

  it("shows a loading state, then an empty state when there are no tables", () => {
    mockUseTables.mockReturnValue({ data: undefined, isLoading: true });
    const { rerender } = render(
      <StudioObjectTree datasourceId={1} datasourceName="Sales DB" dbTypeCode="postgresql" onInsert={onInsert} />
    );
    expect(screen.getByText("Loading…")).toBeInTheDocument();

    mockUseTables.mockReturnValue({ data: [], isLoading: false });
    rerender(<StudioObjectTree datasourceId={1} datasourceName="Sales DB" dbTypeCode="postgresql" onInsert={onInsert} />);
    expect(screen.getByText("No tables introspected yet.")).toBeInTheDocument();
  });
});
