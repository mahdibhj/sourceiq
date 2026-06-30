import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { DatasourceDashboard } from "@/types/catalog";
import { DatasourceDashboardTab } from "./datasource-dashboard-tab";

const mockUseDatasourceDashboard = vi.fn();
const mockUsePendingDescriptions = vi.fn();
const mockProfileAll = { mutateAsync: vi.fn(), isPending: false };
const mockNarrateDatasource = { mutateAsync: vi.fn(), isPending: false };
const mockNarrateTables = { mutateAsync: vi.fn(), isPending: false };
const mockNarrateColumns = { mutateAsync: vi.fn(), isPending: false };
const mockUpdateDescription = { mutateAsync: vi.fn(), isPending: false };
const mockApproveAll = { mutateAsync: vi.fn(), isPending: false };
const mockSmallTablesCount = vi.fn();
const mockDeleteSmallTables = { mutateAsync: vi.fn(), isPending: false };

vi.mock("@/hooks/useCatalog", () => ({
  useDatasourceDashboard: (...args: unknown[]) => mockUseDatasourceDashboard(...args),
  usePendingDescriptions: (...args: unknown[]) => mockUsePendingDescriptions(...args),
  useTriggerProfileAll: () => mockProfileAll,
  useTriggerNarrateDatasource: () => mockNarrateDatasource,
  useTriggerNarrateTables: () => mockNarrateTables,
  useTriggerNarrateDatasourceColumns: () => mockNarrateColumns,
  useUpdateDatasourceDescription: () => mockUpdateDescription,
  useApproveAllDescriptions: () => mockApproveAll,
  useSmallTablesCount: (...args: unknown[]) => mockSmallTablesCount(...args),
  useDeleteSmallTables: () => mockDeleteSmallTables,
}));

// The Documentation panel (apps.knowledge) is embedded in this tab but is its
// own concern with its own tests — stubbed here so this file keeps testing the
// dashboard, not the document list.
const mockMutation = { mutate: vi.fn(), mutateAsync: vi.fn(), isPending: false };
vi.mock("@/hooks/useKnowledge", () => ({
  useDocuments: () => ({ data: [], isLoading: false, error: null }),
  useDocumentInsights: () => ({ data: [], isLoading: false }),
  useTableInsights: () => ({ data: [] }),
  useUploadDocument: () => mockMutation,
  useAddDocumentFromUrl: () => mockMutation,
  useAddDocumentFromText: () => mockMutation,
  useReanalyzeDocument: () => mockMutation,
  useDeleteDocument: () => mockMutation,
  useUpdateInsight: () => mockMutation,
}));

function dashboard(overrides: Partial<DatasourceDashboard> = {}): DatasourceDashboard {
  return {
    description: "",
    description_source: "manual",
    ai_description: "",
    schema_count: 1,
    total_tables_in_source: 10,
    schema_preview_error: null,
    introspected_table_count: 10,
    profiled_table_count: 8,
    not_profiled_table_count: 2,
    empty_table_count: 0,
    narrated_table_count: 5,
    total_column_count: 40,
    narrated_column_count: 20,
    fully_null_column_count: 0,
    relations_total: 3,
    relations_acknowledged: 2,
    relations_pending: 1,
    ...overrides,
  };
}

describe("DatasourceDashboardTab", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockUsePendingDescriptions.mockReturnValue({ data: { tables: [], columns: [] } });
    mockSmallTablesCount.mockReturnValue({ data: { count: 0 }, isLoading: false });
  });

  it("always shows the Delete tables with few rows button, regardless of empty_table_count", () => {
    mockUseDatasourceDashboard.mockReturnValue({ data: dashboard({ empty_table_count: 0 }), isLoading: false, error: null });
    render(<DatasourceDashboardTab datasourceId={1} />);

    expect(screen.getByRole("button", { name: "Delete tables with few rows…" })).toBeInTheDocument();
  });

  it("opens the delete-small-tables dialog and reports the result on success", async () => {
    mockSmallTablesCount.mockReturnValue({ data: { count: 3 }, isLoading: false });
    mockDeleteSmallTables.mutateAsync = vi.fn().mockResolvedValue({ count: 3 });
    mockUseDatasourceDashboard.mockReturnValue({ data: dashboard(), isLoading: false, error: null });
    render(<DatasourceDashboardTab datasourceId={1} />);

    fireEvent.click(screen.getByRole("button", { name: "Delete tables with few rows…" }));
    expect(screen.getByText("Delete tables with few rows")).toBeInTheDocument();

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Delete 3 tables" }));
    });

    expect(mockDeleteSmallTables.mutateAsync).toHaveBeenCalledWith(0);
    expect(screen.getByText("Deleted 3 tables.")).toBeInTheDocument();
  });

  it("hides Approve all AI descriptions when nothing is pending", () => {
    mockUseDatasourceDashboard.mockReturnValue({ data: dashboard(), isLoading: false, error: null });
    mockUsePendingDescriptions.mockReturnValue({ data: { tables: [], columns: [] } });
    render(<DatasourceDashboardTab datasourceId={1} />);

    expect(screen.queryByRole("button", { name: "Approve all AI descriptions" })).not.toBeInTheDocument();
  });

  it("approves all pending descriptions and shows the result", async () => {
    mockApproveAll.mutateAsync = vi.fn().mockResolvedValue({ tables: 4, columns: 12 });
    mockUseDatasourceDashboard.mockReturnValue({ data: dashboard(), isLoading: false, error: null });
    mockUsePendingDescriptions.mockReturnValue({
      data: { tables: [{ id: 1, schema_name: "public", table_name: "orders", ai_description: "x" }], columns: [] },
    });
    render(<DatasourceDashboardTab datasourceId={1} />);

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Approve all AI descriptions" }));
    });

    expect(mockApproveAll.mutateAsync).toHaveBeenCalled();
    expect(screen.getByText("Approved 4 table descriptions and 12 column descriptions.")).toBeInTheDocument();
  });

  it("surfaces an error if approve-all fails", async () => {
    mockApproveAll.mutateAsync = vi.fn().mockRejectedValue(new Error("boom"));
    mockUseDatasourceDashboard.mockReturnValue({ data: dashboard(), isLoading: false, error: null });
    mockUsePendingDescriptions.mockReturnValue({
      data: { tables: [{ id: 1, schema_name: "public", table_name: "orders", ai_description: "x" }], columns: [] },
    });
    render(<DatasourceDashboardTab datasourceId={1} />);

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Approve all AI descriptions" }));
    });

    expect(screen.getByRole("alert")).toHaveTextContent("boom");
  });
});
