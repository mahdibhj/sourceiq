import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { useCatalogTabsStore } from "@/stores/catalog-tabs";
import type { DsTableSummary } from "@/types/catalog";
import { CatalogTree } from "./catalog-tree";

const mockUseDatasources = vi.fn();
const mockUseTables = vi.fn();
const mockUseSchemaPreview = vi.fn();
const mockUseTriggerIntrospect = vi.fn();

vi.mock("@/hooks/useCatalog", () => ({
  useDatasources: (...args: unknown[]) => mockUseDatasources(...args),
  useTables: (...args: unknown[]) => mockUseTables(...args),
  useSchemaPreview: (...args: unknown[]) => mockUseSchemaPreview(...args),
  useTriggerIntrospect: (...args: unknown[]) => mockUseTriggerIntrospect(...args),
}));

function table(overrides: Partial<DsTableSummary> = {}): DsTableSummary {
  return {
    id: 1,
    datasource: 100,
    schema_name: "public",
    table_name: "orders",
    row_count: 42,
    is_documented: false,
    table_role: "transaction",
    documentation_status: "not_started",
    api_source: null,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    ...overrides,
  };
}

describe("CatalogTree", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockUseTables.mockReturnValue({ data: undefined, isLoading: false, error: null });
    mockUseSchemaPreview.mockReturnValue({ data: undefined, isLoading: false, error: null });
    mockUseTriggerIntrospect.mockReturnValue({ mutateAsync: vi.fn(), isPending: false });
    useCatalogTabsStore.setState({ openTabs: [], activeTab: null });
  });

  it("shows a loading state", () => {
    mockUseDatasources.mockReturnValue({ data: undefined, isLoading: true });
    render(<CatalogTree projectId={1} />);
    expect(screen.getByText("Loading…")).toBeInTheDocument();
  });

  it("shows an empty state", () => {
    mockUseDatasources.mockReturnValue({ data: [], isLoading: false });
    render(<CatalogTree projectId={1} />);
    expect(screen.getByText("No datasources connected yet.")).toBeInTheDocument();
  });

  it("lists datasources collapsed by default", () => {
    mockUseDatasources.mockReturnValue({
      data: [{ id: 100, name: "Sales DB", db_type: { code: "postgresql" } }],
      isLoading: false,
    });
    render(<CatalogTree projectId={1} />);
    expect(screen.getByText("Sales DB")).toBeInTheDocument();
    expect(screen.queryByText("public")).not.toBeInTheDocument();
  });

  it("expanding a datasource enables its table query and shows schema groups", () => {
    mockUseDatasources.mockReturnValue({
      data: [{ id: 100, name: "Sales DB", db_type: { code: "postgresql" } }],
      isLoading: false,
    });
    mockUseTables.mockReturnValue({
      data: [table(), table({ id: 2, table_name: "customers" })],
      isLoading: false,
      error: null,
    });

    render(<CatalogTree projectId={1} />);
    fireEvent.click(screen.getByLabelText("Expand schema list"));

    expect(mockUseTables).toHaveBeenCalledWith(100, { enabled: true, refetchInterval: false });
    expect(screen.getByText("public")).toBeInTheDocument();
    expect(screen.getByText("orders")).toBeInTheDocument();
    expect(screen.getByText("customers")).toBeInTheDocument();
  });

  it("marks an API child table as nested in its parent", () => {
    mockUseDatasources.mockReturnValue({
      data: [{ id: 100, name: "Shop API", db_type: { code: "rest_api" } }],
      isLoading: false,
    });
    mockUseTables.mockReturnValue({
      data: [
        table({ schema_name: "api", api_source: { endpoint: "orders", path: "/orders", json_path: "", parent: null } }),
        table({
          id: 2,
          schema_name: "api",
          table_name: "orders__lines",
          api_source: { endpoint: "orders", path: "/orders", json_path: "lines", parent: "api.orders" },
        }),
      ],
      isLoading: false,
      error: null,
    });

    render(<CatalogTree projectId={1} />);
    fireEvent.click(screen.getByLabelText("Expand schema list"));

    expect(screen.getAllByTitle("Nested in api.orders")).toHaveLength(1);
  });

  it("shows the no-tables hint when a datasource has no tables yet", () => {
    mockUseDatasources.mockReturnValue({
      data: [{ id: 100, name: "Sales DB", db_type: { code: "postgresql" } }],
      isLoading: false,
    });
    mockUseTables.mockReturnValue({ data: [], isLoading: false, error: null });

    render(<CatalogTree projectId={1} />);
    fireEvent.click(screen.getByLabelText("Expand schema list"));

    expect(screen.getByText("No tables yet — click Introspect above.")).toBeInTheDocument();
  });

  it("clicking a table opens it in the catalog tabs store", () => {
    mockUseDatasources.mockReturnValue({
      data: [{ id: 100, name: "Sales DB", db_type: { code: "postgresql" } }],
      isLoading: false,
    });
    mockUseTables.mockReturnValue({ data: [table()], isLoading: false, error: null });

    render(<CatalogTree projectId={1} />);
    fireEvent.click(screen.getByLabelText("Expand schema list"));
    fireEvent.click(screen.getByText("orders"));

    expect(useCatalogTabsStore.getState().activeTab).toEqual({ kind: "table", id: 1 });
  });

  it("clicking the datasource name opens its dashboard tab", () => {
    mockUseDatasources.mockReturnValue({
      data: [{ id: 100, name: "Sales DB", db_type: { code: "postgresql" } }],
      isLoading: false,
    });
    render(<CatalogTree projectId={1} />);

    fireEvent.click(screen.getByText("Sales DB"));
    expect(useCatalogTabsStore.getState().activeTab).toEqual({ kind: "dashboard", id: 100, name: "Sales DB" });
  });

  it("opens the introspect picker dialog", () => {
    mockUseDatasources.mockReturnValue({
      data: [{ id: 100, name: "Sales DB", db_type: { code: "postgresql" } }],
      isLoading: false,
    });
    render(<CatalogTree projectId={1} />);

    expect(screen.queryByText("Select tables to introspect")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Introspect" }));
    expect(screen.getByText("Select tables to introspect")).toBeInTheDocument();
  });
});
