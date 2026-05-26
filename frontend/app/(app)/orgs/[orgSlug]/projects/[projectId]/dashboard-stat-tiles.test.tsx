import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ProjectDashboardStats } from "@/types/project";
import { DashboardStatTiles } from "./dashboard-stat-tiles";

const mockUseDashboardBreakdown = vi.fn();

vi.mock("@/hooks/useProjects", () => ({
  useDashboardBreakdown: (...args: unknown[]) => mockUseDashboardBreakdown(...args),
}));

function stats(overrides: Partial<ProjectDashboardStats> = {}): ProjectDashboardStats {
  return {
    datasource_count: 2,
    source_table_count: 10,
    profiled_table_count: 7,
    relation_count: 4,
    insight_count: 3,
    approved_kpi_count: 5,
    final_query_count: 6,
    total_tokens: 1_500_000,
    ...overrides,
  };
}

describe("DashboardStatTiles", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockUseDashboardBreakdown.mockReturnValue({ data: undefined, isLoading: false, error: null });
  });

  it("renders all 8 tiles with their values", () => {
    render(<DashboardStatTiles projectId={1} stats={stats()} />);
    expect(screen.getAllByRole("button")).toHaveLength(8);
    expect(screen.getByText("Profiled tables")).toBeInTheDocument();
    expect(screen.getByText("7")).toBeInTheDocument();
    expect(screen.getByText("Relationships")).toBeInTheDocument();
    expect(screen.getByText("4")).toBeInTheDocument();
    expect(screen.getByText("Documented insights")).toBeInTheDocument();
    expect(screen.getByText("3")).toBeInTheDocument();
    expect(screen.getByText("Datasources")).toBeInTheDocument();
    expect(screen.getByText("2")).toBeInTheDocument();
    expect(screen.getByText("Approved KPIs")).toBeInTheDocument();
    expect(screen.getByText("5")).toBeInTheDocument();
    expect(screen.getByText("Tokens consumed")).toBeInTheDocument();
    expect(screen.getByText("1.50M")).toBeInTheDocument();
  });

  it("shows no breakdown panel until a tile is clicked", () => {
    render(<DashboardStatTiles projectId={1} stats={stats()} />);
    expect(mockUseDashboardBreakdown).not.toHaveBeenCalled();
    expect(screen.queryByText("Approved KPIs by domain")).not.toBeInTheDocument();
  });

  it("clicking a tile fetches and reveals its breakdown", () => {
    mockUseDashboardBreakdown.mockReturnValue({
      data: { tile: "approved_kpis", items: [{ label: "Finance", value: 5 }] },
      isLoading: false,
      error: null,
    });
    render(<DashboardStatTiles projectId={1} stats={stats()} />);

    fireEvent.click(screen.getByRole("button", { name: /^Approved KPIs/ }));

    expect(screen.getByText("Approved KPIs by domain")).toBeInTheDocument();
    expect(screen.getByText("Finance")).toBeInTheDocument();
    expect(mockUseDashboardBreakdown).toHaveBeenLastCalledWith(1, "approved_kpis", undefined);
  });

  it("clicking the same tile again collapses the panel", () => {
    render(<DashboardStatTiles projectId={1} stats={stats()} />);
    const button = screen.getByRole("button", { name: /^Approved KPIs/ });

    fireEvent.click(button);
    expect(screen.getByText("Approved KPIs by domain")).toBeInTheDocument();

    fireEvent.click(button);
    expect(screen.queryByText("Approved KPIs by domain")).not.toBeInTheDocument();
  });

  it("clicking a second tile stacks its panel on top, keeping the first open", () => {
    render(<DashboardStatTiles projectId={1} stats={stats()} />);

    fireEvent.click(screen.getByRole("button", { name: /^Approved KPIs/ }));
    fireEvent.click(screen.getByRole("button", { name: /^Relationships/ }));

    const titles = screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent);
    expect(titles).toEqual(["Relationships by review status", "Approved KPIs by domain"]);
  });

  it("the panel's − button hides that panel and deactivates its tile", () => {
    render(<DashboardStatTiles projectId={1} stats={stats()} />);
    const tile = screen.getByRole("button", { name: /^Approved KPIs/ });

    fireEvent.click(tile);
    fireEvent.click(screen.getByRole("button", { name: /^Relationships/ }));
    expect(tile).toHaveAttribute("aria-pressed", "true");

    fireEvent.click(screen.getByRole("button", { name: "Hide Approved KPIs by domain" }));

    expect(screen.queryByText("Approved KPIs by domain")).not.toBeInTheDocument();
    expect(screen.getByText("Relationships by review status")).toBeInTheDocument();
    expect(tile).toHaveAttribute("aria-pressed", "false");
  });

  it("shows a loading state while the breakdown is fetching", () => {
    mockUseDashboardBreakdown.mockReturnValue({ data: undefined, isLoading: true, error: null });
    render(<DashboardStatTiles projectId={1} stats={stats()} />);
    fireEvent.click(screen.getByRole("button", { name: /^Approved KPIs/ }));
    expect(screen.getByText("Loading…")).toBeInTheDocument();
  });

  it("shows an error state when the breakdown fails to load", () => {
    mockUseDashboardBreakdown.mockReturnValue({
      data: undefined,
      isLoading: false,
      error: new Error("Failed to load breakdown."),
    });
    render(<DashboardStatTiles projectId={1} stats={stats()} />);
    fireEvent.click(screen.getByRole("button", { name: /^Approved KPIs/ }));
    expect(screen.getByText("Failed to load breakdown.")).toBeInTheDocument();
  });

  it("shows an empty state when every breakdown value is zero", () => {
    mockUseDashboardBreakdown.mockReturnValue({
      data: { tile: "approved_kpis", items: [{ label: "Finance", value: 0 }] },
      isLoading: false,
      error: null,
    });
    render(<DashboardStatTiles projectId={1} stats={stats()} />);
    fireEvent.click(screen.getByRole("button", { name: /^Approved KPIs/ }));
    expect(screen.getByText("No data yet.")).toBeInTheDocument();
  });

  it("only the tokens tile shows a dimension toggle, defaulting to task", () => {
    render(<DashboardStatTiles projectId={1} stats={stats()} />);

    const kpiTile = screen.getByRole("button", { name: /^Approved KPIs/ });
    fireEvent.click(kpiTile);
    expect(screen.queryByRole("button", { name: "By task" })).not.toBeInTheDocument();
    fireEvent.click(kpiTile);

    fireEvent.click(screen.getByRole("button", { name: /Tokens consumed/ }));
    expect(screen.getByRole("button", { name: "By task" })).toBeInTheDocument();
    expect(mockUseDashboardBreakdown).toHaveBeenLastCalledWith(1, "tokens", "task");
  });

  it("switching the tokens dimension re-fetches with the new dimension", () => {
    render(<DashboardStatTiles projectId={1} stats={stats()} />);
    fireEvent.click(screen.getByRole("button", { name: /Tokens consumed/ }));

    fireEvent.click(screen.getByRole("button", { name: "By provider" }));
    expect(mockUseDashboardBreakdown).toHaveBeenLastCalledWith(1, "tokens", "provider");
  });
});
