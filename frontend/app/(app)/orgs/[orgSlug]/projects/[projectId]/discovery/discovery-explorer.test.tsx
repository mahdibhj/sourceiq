import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { DsTableSummary } from "@/types/catalog";
import { DiscoveryExplorer } from "./discovery-explorer";

const mockUseDatasources = vi.fn();
const mockUseSchemaPreview = vi.fn();
const mockUseTables = vi.fn();
const introspect = vi.fn();
const refetchPreview = vi.fn();

vi.mock("@/hooks/useCatalog", () => ({
  useDatasources: (...args: unknown[]) => mockUseDatasources(...args),
  useSchemaPreview: (...args: unknown[]) => mockUseSchemaPreview(...args),
  useTables: (...args: unknown[]) => mockUseTables(...args),
  useTriggerIntrospect: () => ({ mutateAsync: introspect, isPending: false }),
}));

function table(id: number, schema: string, name: string): DsTableSummary {
  return {
    id,
    datasource: 1,
    schema_name: schema,
    table_name: name,
    row_count: 10,
    is_documented: false,
    table_role: "unknown",
    documentation_status: "not_started",
    api_source: null,
    created_at: "",
    updated_at: "",
  };
}

const DATASOURCES = [
  { id: 1, name: "ERP", db_type: { kind: "sql" } },
  { id: 2, name: "Shop API", db_type: { kind: "api" } },
];

function renderExplorer(props: Partial<{ canRun: boolean; canViewDatasources: boolean }> = {}) {
  return render(
    <DiscoveryExplorer orgSlug="acme" projectId={1} canRun={props.canRun ?? true} canViewDatasources={props.canViewDatasources ?? true} />
  );
}

describe("DiscoveryExplorer", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockUseDatasources.mockReturnValue({ data: DATASOURCES, isLoading: false });
    mockUseSchemaPreview.mockReturnValue({
      data: [{ schema_name: "dbo", tables: ["customers", "invoices", "orders"] }],
      isLoading: false,
      isFetching: false,
      error: null,
      refetch: refetchPreview,
    });
    mockUseTables.mockReturnValue({
      data: [table(11, "dbo", "orders"), table(12, "dbo", "legacy")],
      isLoading: false,
      error: null,
    });
    introspect.mockResolvedValue({ status: "queued", deleted_count: 1 });
  });

  it("compares what the source exposes with the catalog", () => {
    renderExplorer();
    expect(screen.getByRole("heading", { name: "Discovery" })).toBeInTheDocument();
    expect(mockUseSchemaPreview).toHaveBeenCalledWith(1);
    const newSection = screen.getByRole("region", { name: /New in source/ });
    expect(within(newSection).getByText("dbo.customers")).toBeInTheDocument();
    expect(within(newSection).getByText("dbo.invoices")).toBeInTheDocument();
    const missing = screen.getByRole("region", { name: /Missing from source/ });
    expect(within(missing).getByRole("link", { name: "dbo.legacy" })).toHaveAttribute(
      "href",
      "/orgs/acme/projects/1/catalog?openTable=12"
    );
    const catalogued = screen.getByRole("region", { name: /Already catalogued/ });
    expect(within(catalogued).getByRole("link", { name: "dbo.orders" })).toBeInTheDocument();
  });

  it("switches data source", () => {
    renderExplorer();
    fireEvent.click(within(screen.getByRole("group", { name: "Data source" })).getByRole("button", { name: "Shop API" }));
    expect(mockUseSchemaPreview).toHaveBeenLastCalledWith(2);
    expect(screen.getByText(/exposes the endpoints configured on it/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Data Sources" })).toHaveAttribute("href", "/orgs/acme/projects/1/datasources");
  });

  it("introspects the selection, keeping the catalogued objects, after confirming removals", async () => {
    renderExplorer();
    fireEvent.click(screen.getByRole("checkbox", { name: "Select dbo.invoices" }));
    fireEvent.click(screen.getByRole("button", { name: "Introspect selected (1)" }));
    // dbo.legacy is gone from the source: introspection would drop it, so ask first.
    expect(introspect).not.toHaveBeenCalled();
    expect(screen.getByRole("alert")).toHaveTextContent(/will be removed from the catalog/);

    fireEvent.click(screen.getByRole("button", { name: "Remove and introspect" }));
    await waitFor(() =>
      expect(introspect).toHaveBeenCalledWith([
        { schema_name: "dbo", table_name: "orders" },
        { schema_name: "dbo", table_name: "invoices" },
      ])
    );
    expect(await screen.findByRole("status")).toHaveTextContent(/Introspection queued for 1 new object/);
    // The catalog is re-read while the background introspection runs.
    expect(mockUseTables).toHaveBeenLastCalledWith(1, { refetchInterval: 3000 });
  });

  it("introspects straight away when nothing would be removed", async () => {
    mockUseTables.mockReturnValue({ data: [table(11, "dbo", "orders")], isLoading: false, error: null });
    introspect.mockResolvedValue({ status: "queued", deleted_count: 0 });
    renderExplorer();
    fireEvent.click(screen.getByRole("button", { name: "Select all" }));
    fireEvent.click(screen.getByRole("button", { name: "Introspect selected (2)" }));
    await waitFor(() => expect(introspect).toHaveBeenCalledTimes(1));
    expect(introspect.mock.calls[0][0]).toHaveLength(3);
  });

  it("hides selection and introspection without catalog: run", () => {
    renderExplorer({ canRun: false });
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Introspect selected/ })).not.toBeInTheDocument();
    // The comparison itself stays readable.
    expect(screen.getByText("dbo.customers")).toBeInTheDocument();
  });

  it("reports a source that cannot be read", () => {
    mockUseSchemaPreview.mockReturnValue({
      data: undefined,
      isLoading: false,
      isFetching: false,
      error: new Error("Could not read schema: timeout"),
      refetch: refetchPreview,
    });
    renderExplorer();
    expect(screen.getByRole("alert")).toHaveTextContent("timeout");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(refetchPreview).toHaveBeenCalled();
  });

  it("asks for a data source first when there is none", () => {
    mockUseDatasources.mockReturnValue({ data: [], isLoading: false });
    renderExplorer();
    expect(screen.getByText(/No data source yet/)).toBeInTheDocument();
  });
});
