import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { DataSource } from "@/types/datasource";
import type { QualityReport } from "@/types/quality";
import { QualityExplorer } from "./quality-explorer";

const mockUseDatasources = vi.fn();
const mockUseProjectQuality = vi.fn();

vi.mock("@/hooks/useCatalog", () => ({
  useDatasources: (...args: unknown[]) => mockUseDatasources(...args),
}));

vi.mock("@/hooks/useQuality", () => ({
  useProjectQuality: (...args: unknown[]) => mockUseProjectQuality(...args),
}));

// The rules / integrity panel has its own tests (quality-checks.test.tsx);
// here only what the explorer hands it matters.
const mockPanel = vi.fn();
vi.mock("./quality-checks", () => ({
  QualityChecksPanel: (props: unknown) => {
    mockPanel(props);
    return <div data-testid="checks-panel" />;
  },
}));

const orders = { table_id: 11, datasource_id: 1, datasource: "ERP", table: "dbo.orders" };
const customers = { table_id: 12, datasource_id: 1, datasource: "ERP", table: "dbo.customers" };
const legacy = { table_id: 21, datasource_id: 2, datasource: "CRM", table: "public.legacy" };

function report(overrides: Partial<QualityReport> = {}): QualityReport {
  return {
    table_count: 4,
    profiled_count: 3,
    not_profiled: [legacy],
    empty_tables: [],
    without_primary_key: [orders],
    mostly_null: [
      { ...orders, column_id: 101, column: "notes", null_percent: 97 },
      { ...customers, column_id: 102, column: "fax", null_percent: 60 },
    ],
    constant_columns: [{ ...customers, column_id: 103, column: "country" }],
    ...overrides,
  };
}

function renderExplorer() {
  return render(<QualityExplorer orgSlug="acme" projectId={1} />);
}

describe("QualityExplorer", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockUseDatasources.mockReturnValue({
      data: [
        { id: 1, name: "ERP" },
        { id: 2, name: "CRM" },
      ] as DataSource[],
    });
    mockUseProjectQuality.mockReturnValue({ data: report(), isLoading: false, error: null });
  });

  it("summarises coverage and the issue count per category", () => {
    renderExplorer();
    expect(screen.getByRole("heading", { name: "Quality & Integrity" })).toBeInTheDocument();
    expect(screen.getByText("3/4")).toBeInTheDocument();
    expect(screen.getByText("75% coverage")).toBeInTheDocument();
    const mostlyNull = screen.getByRole("region", { name: /Mostly null columns/ });
    expect(within(mostlyNull).getAllByRole("row")).toHaveLength(3); // header + 2 findings
  });

  it("links each finding's table to the Schema Explorer deep link", () => {
    renderExplorer();
    const noPk = screen.getByRole("region", { name: /No primary key/ });
    expect(within(noPk).getByRole("link", { name: "dbo.orders" })).toHaveAttribute(
      "href",
      "/orgs/acme/projects/1/catalog?openTable=11"
    );
  });

  it("keeps mostly-null columns worst first with their null %", () => {
    renderExplorer();
    const rows = within(screen.getByRole("region", { name: /Mostly null columns/ })).getAllByRole("row");
    expect(rows[1]).toHaveTextContent("notes");
    expect(rows[1]).toHaveTextContent("97%");
    expect(rows[2]).toHaveTextContent("fax");
  });

  it("says when a category has no finding", () => {
    renderExplorer();
    const empty = screen.getByRole("region", { name: /Empty tables/ });
    expect(within(empty).getByText("None found.")).toBeInTheDocument();
  });

  it("explains that profiling must run first when nothing is profiled", () => {
    mockUseProjectQuality.mockReturnValue({
      data: report({ profiled_count: 0, not_profiled: [orders, customers, legacy], mostly_null: [], constant_columns: [] }),
      isLoading: false,
      error: null,
    });
    renderExplorer();
    expect(screen.getByText(/Profiling must run first/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open Schema Explorer" })).toHaveAttribute(
      "href",
      "/orgs/acme/projects/1/catalog"
    );
    expect(screen.queryByRole("region", { name: /Mostly null columns/ })).not.toBeInTheDocument();
  });

  it("shows an empty state when no table is catalogued", () => {
    mockUseProjectQuality.mockReturnValue({
      data: report({ table_count: 0, profiled_count: 0, not_profiled: [], without_primary_key: [], mostly_null: [], constant_columns: [] }),
      isLoading: false,
      error: null,
    });
    renderExplorer();
    expect(screen.getByText(/No table is catalogued yet/)).toBeInTheDocument();
  });

  it("narrows the findings to the data sources picked in the filter", () => {
    renderExplorer();
    expect(mockUseProjectQuality).toHaveBeenLastCalledWith(1, []);
    fireEvent.click(screen.getByRole("button", { name: "CRM" }));
    expect(mockUseProjectQuality).toHaveBeenLastCalledWith(1, [2]);
    expect(screen.getByRole("button", { name: "CRM" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(screen.getByRole("button", { name: "All data sources" }));
    expect(mockUseProjectQuality).toHaveBeenLastCalledWith(1, []);
  });

  it("hands the rules panel the filter and the caller's rights", () => {
    render(<QualityExplorer orgSlug="acme" projectId={1} canEdit canRun={false} />);
    expect(screen.getByTestId("checks-panel")).toBeInTheDocument();
    expect(mockPanel).toHaveBeenLastCalledWith(
      expect.objectContaining({ projectId: 1, selectedDatasourceIds: [], canEdit: true, canRun: false })
    );
    fireEvent.click(screen.getByRole("button", { name: "ERP" }));
    expect(mockPanel).toHaveBeenLastCalledWith(expect.objectContaining({ selectedDatasourceIds: [1] }));
  });

  it("shows no rules panel while nothing is catalogued", () => {
    mockUseProjectQuality.mockReturnValue({
      data: report({ table_count: 0, profiled_count: 0, not_profiled: [], without_primary_key: [], mostly_null: [], constant_columns: [] }),
      isLoading: false,
      error: null,
    });
    renderExplorer();
    expect(screen.queryByTestId("checks-panel")).not.toBeInTheDocument();
  });

  it("surfaces a load error", () => {
    mockUseProjectQuality.mockReturnValue({ data: undefined, isLoading: false, error: new Error("Boom") });
    renderExplorer();
    expect(screen.getByText("Boom")).toBeInTheDocument();
  });
});
