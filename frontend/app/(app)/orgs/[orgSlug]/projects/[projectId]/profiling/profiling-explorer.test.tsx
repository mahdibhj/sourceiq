import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ProjectProfiling } from "@/types/profiling";
import { ProfilingExplorer } from "./profiling-explorer";

const mockUseProjectProfiling = vi.fn();
const mockUseDatasources = vi.fn();
const mockUseTable = vi.fn();
const profileTable = vi.fn();
const profileDatasource = vi.fn();

vi.mock("@/hooks/useProfiling", () => ({
  useProjectProfiling: (...args: unknown[]) => mockUseProjectProfiling(...args),
  useProfileTable: () => ({ mutateAsync: profileTable, isPending: false }),
  useProfileDatasource: () => ({ mutateAsync: profileDatasource, isPending: false }),
}));
vi.mock("@/hooks/useCatalog", () => ({
  useDatasources: (...args: unknown[]) => mockUseDatasources(...args),
  useTable: (...args: unknown[]) => mockUseTable(...args),
}));

const PROFILING: ProjectProfiling = {
  null_heavy_threshold_percent: 50,
  table_count: 3,
  profiled_count: 1,
  datasources: [
    {
      id: 1,
      name: "ERP",
      db_type: "postgresql",
      source_kind: "sql",
      table_count: 2,
      profiled_count: 1,
      null_heavy_column_count: 2,
      tables: [
        {
          id: 11,
          schema_name: "dbo",
          table_name: "invoices",
          row_count: 1200,
          profiled: true,
          column_count: 8,
          profiled_column_count: 7,
          null_heavy_column_count: 2,
          documentation_status: "draft",
          is_api_child: false,
        },
        {
          id: 12,
          schema_name: "dbo",
          table_name: "customers",
          row_count: null,
          profiled: false,
          column_count: 3,
          profiled_column_count: 0,
          null_heavy_column_count: 0,
          documentation_status: "not_started",
          is_api_child: false,
        },
      ],
    },
    {
      id: 2,
      name: "CRM",
      db_type: "mssql",
      source_kind: "sql",
      table_count: 1,
      profiled_count: 0,
      null_heavy_column_count: 0,
      tables: [
        {
          id: 21,
          schema_name: "dbo",
          table_name: "accounts",
          row_count: null,
          profiled: false,
          column_count: 4,
          profiled_column_count: 0,
          null_heavy_column_count: 0,
          documentation_status: "not_started",
          is_api_child: false,
        },
      ],
    },
  ],
};

function renderExplorer(canRun = true) {
  return render(<ProfilingExplorer orgSlug="acme" projectId={1} canRun={canRun} />);
}

describe("ProfilingExplorer", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockUseProjectProfiling.mockReturnValue({ data: PROFILING, isLoading: false, error: null });
    mockUseDatasources.mockReturnValue({
      data: [
        { id: 1, name: "ERP" },
        { id: 2, name: "CRM" },
      ],
    });
    mockUseTable.mockReturnValue({
      isLoading: false,
      error: null,
      data: {
        id: 11,
        schema_name: "dbo",
        table_name: "invoices",
        columns: [
          {
            id: 1,
            name: "amount",
            data_type: "numeric",
            is_primary_key: false,
            null_percentage: 75,
            distinct_percentage: 40,
            profiling_stats: { null_count: 900, min: 1, max: 999 },
          },
          {
            id: 2,
            name: "id",
            data_type: "int",
            is_primary_key: true,
            null_percentage: 0,
            distinct_percentage: 100,
            profiling_stats: { null_count: 0 },
          },
        ],
      },
    });
    profileTable.mockResolvedValue({ status: "queued" });
    profileDatasource.mockResolvedValue({ status: "queued", count: 2 });
  });

  it("renders coverage tiles and one section per data source", () => {
    renderExplorer();
    expect(screen.getByRole("heading", { name: "Data Profiling" })).toBeInTheDocument();
    expect(screen.getByText("1/3")).toBeInTheDocument();
    expect(screen.getByText("33% coverage")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "ERP" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "CRM" })).toBeInTheDocument();
    expect(screen.getByText("1,200")).toBeInTheDocument();
    expect(screen.getAllByText("Not profiled").length).toBeGreaterThan(0);
    expect(screen.getAllByRole("link", { name: "Open" })[0]).toHaveAttribute(
      "href",
      "/orgs/acme/projects/1/catalog?openTable=11"
    );
  });

  it("filters by data source", () => {
    renderExplorer();
    const group = screen.getByRole("group", { name: "Filter by data source" });
    fireEvent.click(within(group).getByRole("button", { name: "CRM" }));
    expect(mockUseProjectProfiling).toHaveBeenLastCalledWith(1, [2], { refetchInterval: false });
  });

  it("queues profiling for a table and for a whole data source", async () => {
    renderExplorer();
    fireEvent.click(screen.getByRole("button", { name: "Profile dbo.customers" }));
    await waitFor(() => expect(profileTable).toHaveBeenCalledWith(12));
    expect(await screen.findByRole("status")).toHaveTextContent("Profiling queued for dbo.customers.");
    // Coverage is re-read while the background work runs.
    expect(mockUseProjectProfiling).toHaveBeenLastCalledWith(1, [], { refetchInterval: 3000 });

    fireEvent.click(screen.getByRole("button", { name: "Profile all tables of ERP" }));
    await waitFor(() => expect(profileDatasource).toHaveBeenCalledWith({ datasourceId: 1, scope: "all" }));
    fireEvent.click(screen.getByRole("button", { name: "Profile unprofiled tables of CRM" }));
    await waitFor(() => expect(profileDatasource).toHaveBeenCalledWith({ datasourceId: 2, scope: "unprofiled" }));
  });

  it("hides every profiling action without catalog: run", () => {
    renderExplorer(false);
    expect(screen.queryByRole("button", { name: /^Profile / })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Profile all" })).not.toBeInTheDocument();
    expect(screen.queryByText("Re-profile")).not.toBeInTheDocument();
  });

  it("surfaces an action error", async () => {
    profileTable.mockRejectedValue(new Error("No connection"));
    renderExplorer();
    fireEvent.click(screen.getByRole("button", { name: "Profile dbo.invoices" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("No connection");
  });

  it("drills down into column statistics", () => {
    renderExplorer();
    fireEvent.click(screen.getByRole("button", { name: "Show column statistics of dbo.invoices" }));
    expect(mockUseTable).toHaveBeenCalledWith(11);
    const columns = screen.getByRole("table", { name: "Columns of dbo.invoices" });
    expect(within(columns).getByText("amount")).toBeInTheDocument();
    expect(within(columns).getByText("75%")).toBeInTheDocument();
    expect(within(columns).getByText("999")).toBeInTheDocument();
    expect(within(columns).getByText("PK")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Hide column statistics of dbo.invoices" }));
    expect(screen.queryByRole("table", { name: "Columns of dbo.invoices" })).not.toBeInTheDocument();
  });

  it("explains an empty catalog", () => {
    mockUseProjectProfiling.mockReturnValue({
      data: { null_heavy_threshold_percent: 50, table_count: 0, profiled_count: 0, datasources: [] },
      isLoading: false,
      error: null,
    });
    renderExplorer();
    expect(screen.getByText(/No table is catalogued yet/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Discovery" })).toHaveAttribute("href", "/orgs/acme/projects/1/discovery");
  });
});
