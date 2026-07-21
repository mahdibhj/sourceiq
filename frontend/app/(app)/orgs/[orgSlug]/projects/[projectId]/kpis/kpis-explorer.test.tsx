import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { KpiDomain, ProjectKpiSummary } from "@/types/kpis";
import { KpisExplorer } from "./kpis-explorer";

vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(),
}));

const mockUseKpiDomains = vi.fn();
const mockUseKpis = vi.fn();
const mockUseCreateKpi = vi.fn();
const mockArchiveKpi = { mutateAsync: vi.fn(), isPending: false };
const mockUnarchiveKpi = { mutateAsync: vi.fn(), isPending: false };

vi.mock("@/hooks/useKpis", () => ({
  useKpiDomains: (...args: unknown[]) => mockUseKpiDomains(...args),
  useKpis: (...args: unknown[]) => mockUseKpis(...args),
  useCreateKpi: (...args: unknown[]) => mockUseCreateKpi(...args),
  useArchiveKpi: () => mockArchiveKpi,
  useUnarchiveKpi: () => mockUnarchiveKpi,
}));

const mockUseUiOrder = vi.fn();
const mockSaveUiOrderMutate = vi.fn();

vi.mock("@/hooks/useUiOrder", () => ({
  useUiOrder: (...args: unknown[]) => mockUseUiOrder(...args),
  useSaveUiOrder: () => ({ mutate: mockSaveUiOrderMutate, isPending: false, isError: false }),
}));

// KpiDetailDrawer pulls in a much larger hook surface (lineage, catalog
// pickers, ...) unrelated to what this test exercises — stub it out so the
// drawer's own dependencies don't need mocking here.
vi.mock("./kpi-detail-drawer", () => ({
  KpiDetailDrawer: () => null,
}));

function domain(overrides: Partial<KpiDomain> = {}): KpiDomain {
  return { id: 1, name: "Finance", code: "finance", description: "", ...overrides };
}

function kpi(overrides: Partial<ProjectKpiSummary> = {}): ProjectKpiSummary {
  return {
    id: 1,
    project: 1,
    domain: 1,
    domain_name: "Finance",
    name: "Gross Margin",
    formula: "Revenue - COGS",
    granularity: "Monthly",
    status: "validated",
    doc_resource: null,
    duplicate_of: null,
    lineage_count: 2,
    is_archived: false,
    archived_at: null,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    ...overrides,
  };
}

describe("KpisExplorer — archiving", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockUseKpiDomains.mockReturnValue({ data: [domain()], isLoading: false });
    mockUseCreateKpi.mockReturnValue({ mutateAsync: vi.fn(), isPending: false });
    mockUseUiOrder.mockReturnValue({ data: { scope: "", order: [] } });
    mockArchiveKpi.mutateAsync = vi.fn();
    mockUnarchiveKpi.mutateAsync = vi.fn();
  });

  it("shows an Archive action for an active KPI and archives it on click", async () => {
    mockUseKpis.mockReturnValue({ data: [kpi()], isLoading: false, error: null });
    mockArchiveKpi.mutateAsync.mockResolvedValue(undefined);

    render(<KpisExplorer orgSlug="acme" projectId={1} />);
    fireEvent.click(screen.getByRole("button", { name: "Archive Gross Margin" }));

    await waitFor(() => expect(mockArchiveKpi.mutateAsync).toHaveBeenCalledWith(1));
  });

  it("switches to the Archived view and lists archived KPIs with an Unarchive action", async () => {
    mockUseKpis.mockImplementation((_projectId: number, options?: { archived?: boolean }) => {
      if (options?.archived) {
        return {
          data: [kpi({ id: 2, name: "Archived KPI", is_archived: true, archived_at: "2026-01-05T00:00:00Z" })],
          isLoading: false,
          error: null,
        };
      }
      return { data: [kpi()], isLoading: false, error: null };
    });

    render(<KpisExplorer orgSlug="acme" projectId={1} />);
    fireEvent.click(screen.getByRole("button", { name: "Archived" }));

    expect(await screen.findByText("Archived KPI")).toBeInTheDocument();
    expect(screen.queryByText("Gross Margin")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "New KPI" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Unarchive" }));
    await waitFor(() => expect(mockUnarchiveKpi.mutateAsync).toHaveBeenCalledWith(2));
  });

  it("shows an error message when archiving fails", async () => {
    mockUseKpis.mockReturnValue({ data: [kpi()], isLoading: false, error: null });
    mockArchiveKpi.mutateAsync.mockRejectedValue(new Error("Only draft KPIs can be archived."));

    render(<KpisExplorer orgSlug="acme" projectId={1} />);
    fireEvent.click(screen.getByRole("button", { name: "Archive Gross Margin" }));

    expect(await screen.findByText("Only draft KPIs can be archived.")).toBeInTheDocument();
  });
});

describe("KpisExplorer — reordering", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockUseCreateKpi.mockReturnValue({ mutateAsync: vi.fn(), isPending: false });
    mockArchiveKpi.mutateAsync = vi.fn();
    mockUnarchiveKpi.mutateAsync = vi.fn();
  });

  it("renders domain tabs in the saved order, with domains not yet reordered appended at the end", () => {
    mockUseKpiDomains.mockReturnValue({
      data: [domain({ id: 1, code: "finance", name: "Finance" }), domain({ id: 2, code: "sales", name: "Sales" })],
      isLoading: false,
    });
    mockUseKpis.mockReturnValue({
      data: [
        kpi({ id: 1, domain: 1, domain_name: "Finance", name: "Gross Margin" }),
        kpi({ id: 2, domain: 2, domain_name: "Sales", name: "Bookings" }),
      ],
      isLoading: false,
      error: null,
    });
    // Only the "kpi_domains" scope has a saved order; per-domain KPI-line
    // scopes fall back to the default (empty) order.
    mockUseUiOrder.mockImplementation((_projectId: number, scope: string) => {
      if (scope === "kpi_domains") return { data: { scope, order: ["sales", "finance"] } };
      return { data: { scope, order: [] } };
    });

    render(<KpisExplorer orgSlug="acme" projectId={1} />);

    const tabLabels = screen.getAllByRole("button", { name: /\(\d+\)/ }).map((el) => el.textContent);
    expect(tabLabels).toEqual(["Sales (1)", "Finance (1)"]);
  });

  it("renders KPI rows within a domain in the saved order", () => {
    mockUseKpiDomains.mockReturnValue({ data: [domain()], isLoading: false });
    mockUseKpis.mockReturnValue({
      data: [
        kpi({ id: 1, name: "Gross Margin" }),
        kpi({ id: 2, name: "Net Margin" }),
      ],
      isLoading: false,
      error: null,
    });
    mockUseUiOrder.mockImplementation((_projectId: number, scope: string) => {
      if (scope === "kpi_lines:1") return { data: { scope, order: ["2", "1"] } };
      return { data: { scope, order: [] } };
    });

    render(<KpisExplorer orgSlug="acme" projectId={1} />);

    const rowNames = screen.getAllByRole("row").slice(1).map((row) => row.textContent);
    expect(rowNames[0]).toContain("Net Margin");
    expect(rowNames[1]).toContain("Gross Margin");
  });
});
