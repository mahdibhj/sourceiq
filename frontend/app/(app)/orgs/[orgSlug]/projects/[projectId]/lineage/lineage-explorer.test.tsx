import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ProjectLineage } from "@/types/lineage";
import { LineageExplorer } from "./lineage-explorer";

const mockUseProjectLineage = vi.fn();
const mockUseSourceRoutine = vi.fn();
const mockScan = vi.fn();

vi.mock("@/hooks/useLineage", () => ({
  useProjectLineage: (...args: unknown[]) => mockUseProjectLineage(...args),
  useSourceRoutine: (...args: unknown[]) => mockUseSourceRoutine(...args),
  useScanRoutines: () => ({ mutate: mockScan, isPending: false, variables: undefined, error: null }),
}));

const LINEAGE: ProjectLineage = {
  kpis: [
    {
      id: 7,
      name: "Gross Margin",
      status: "validated",
      columns: [
        {
          column_id: 70,
          column: "amount",
          table_id: 11,
          table: "dbo.invoices",
          datasource_id: 1,
          datasource: "ERP",
          role: "numerator",
          aggregation: "sum",
        },
      ],
    },
  ],
  queries: [
    {
      id: 42,
      name: "Query 3",
      datasource_id: 1,
      datasource: "ERP",
      tables: [{ id: 11, table: "dbo.invoices", reference: "invoices" }],
      unresolved: ["tmp_staging"],
      ambiguous: ["orders"],
      columns: [
        {
          output: "invoice_total",
          transformation: "derived",
          sources: [
            {
              status: "resolved",
              reference: "dbo.invoices.amount",
              table_id: 11,
              table: "dbo.invoices",
              column_id: 70,
              column: "amount",
            },
          ],
        },
      ],
      column_lineage: { status: "ok", error: "", warnings: [] },
    },
  ],
  routines: [
    {
      id: 5,
      datasource_id: 1,
      datasource: "ERP",
      schema_name: "dbo",
      name: "load_invoices",
      signature: "",
      kind: "procedure",
      table_id: null,
      reads: [
        { reference: "dbo.invoices", status: "resolved", table_id: 11, table: "dbo.invoices" },
        { reference: "customers", status: "ambiguous", table_id: null, table: null },
      ],
      writes: [{ reference: "dw.fact_invoices", status: "unresolved", table_id: null, table: null }],
      calls: ["dbo.refresh_stats"],
      warnings: ["Dynamic SQL (EXEC/EXECUTE of a string) is not analysed: tables it touches are not listed."],
      column_lineage: null,
      fetched_at: "2026-12-01T10:00:00Z",
    },
    {
      id: 6,
      datasource_id: 1,
      datasource: "ERP",
      schema_name: "dbo",
      name: "v_big_invoices",
      signature: "",
      kind: "view",
      table_id: null,
      reads: [{ reference: "dbo.invoices", status: "resolved", table_id: 11, table: "dbo.invoices" }],
      writes: [],
      calls: [],
      warnings: [],
      column_lineage: {
        status: "partial",
        error: "",
        warnings: [],
        columns: [
          {
            output: "who",
            transformation: "direct",
            sources: [
              {
                status: "unresolved",
                reference: "mystery.who",
                table_id: null,
                table: null,
                column_id: null,
                column: null,
              },
            ],
          },
        ],
      },
      fetched_at: "2026-12-01T10:00:00Z",
    },
  ],
  routine_scans: [
    {
      datasource_id: 1,
      datasource: "ERP",
      supported: true,
      status: "success",
      error: "",
      routine_count: 2,
      truncated: false,
      requested_at: "2026-12-01T09:59:00Z",
      finished_at: "2026-12-01T10:00:00Z",
    },
    {
      datasource_id: 2,
      datasource: "Shop API",
      supported: false,
      status: null,
      error: "",
      routine_count: 0,
      truncated: false,
      requested_at: null,
      finished_at: null,
    },
  ],
};

function renderExplorer(canScan = false) {
  return render(<LineageExplorer orgSlug="acme" projectId={1} canScan={canScan} />);
}

describe("LineageExplorer", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockUseProjectLineage.mockReturnValue({ data: LINEAGE, isLoading: false, error: null });
    mockUseSourceRoutine.mockReturnValue({ data: undefined, isLoading: true, error: null });
  });

  it("renders the two sections", () => {
    renderExplorer();
    expect(screen.getByRole("heading", { name: "Data Lineage" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: /KPI → source columns/ })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: /SQL queries → source tables/ })).toBeInTheDocument();
  });

  it("links a KPI to its detail and its source table to Schema Explorer", () => {
    renderExplorer();
    expect(screen.getByRole("link", { name: "Gross Margin" })).toHaveAttribute(
      "href",
      "/orgs/acme/projects/1/kpis?openKpi=7"
    );
    expect(screen.getByText("amount")).toBeInTheDocument();
    expect(screen.getByText("Numerator")).toBeInTheDocument();
    expect(screen.getByText("Sum")).toBeInTheDocument();
    const tableLinks = screen.getAllByRole("link", { name: "dbo.invoices" });
    // KPI column, query table, procedure read, view read.
    expect(tableLinks).toHaveLength(4);
    for (const link of tableLinks) expect(link).toHaveAttribute("href", "/orgs/acme/projects/1/catalog?openTable=11");
  });

  it("links a query to its worksheet and lists unresolved and ambiguous references as notes", () => {
    renderExplorer();
    expect(screen.getByRole("link", { name: "Query 3" })).toHaveAttribute(
      "href",
      "/orgs/acme/projects/1/sqldev?openQueryExec=42"
    );
    expect(screen.getByText("tmp_staging")).toBeInTheDocument();
    expect(screen.getByText("orders")).toBeInTheDocument();
    expect(screen.getAllByText(/Not in the catalog/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/Matches several catalogued tables/).length).toBeGreaterThan(0);
  });

  it("lists views and procedures with what they read, write and call", () => {
    renderExplorer();
    expect(screen.getByRole("heading", { name: /Views & procedures/ })).toBeInTheDocument();
    expect(screen.getByText("dbo.load_invoices()")).toBeInTheDocument();
    expect(screen.getByText("Procedure")).toBeInTheDocument();
    expect(screen.getByText("dw.fact_invoices")).toBeInTheDocument();
    expect(screen.getByText("customers")).toBeInTheDocument();
    expect(screen.getByText("dbo.refresh_stats")).toBeInTheDocument();
    expect(screen.getByText(/Dynamic SQL/)).toBeInTheDocument();
    expect(screen.getByText(/2 objects read/)).toBeInTheDocument();
  });

  it("offers a scan only with sqldev run, and only for sources that have routines", () => {
    renderExplorer(false);
    expect(screen.queryByRole("button", { name: /Rescan|Scan/ })).not.toBeInTheDocument();
    renderExplorer(true);
    const buttons = screen.getAllByRole("button", { name: "Rescan" });
    expect(buttons).toHaveLength(1);
    fireEvent.click(buttons[0]);
    expect(mockScan).toHaveBeenCalledWith(1);
  });

  it("expands a query's column lineage on demand", () => {
    renderExplorer();
    expect(screen.queryByText("invoice_total")).not.toBeInTheDocument();
    // The query's toggle comes first, then the view's.
    fireEvent.click(screen.getAllByRole("button", { name: "Show column lineage (1)" })[0]);
    expect(screen.getByText("invoice_total")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "dbo.invoices.amount" })).toHaveAttribute(
      "href",
      "/orgs/acme/projects/1/catalog?openTable=11"
    );
  });

  it("expands a view's column lineage, unresolved sources shown as written", () => {
    renderExplorer();
    const buttons = screen.getAllByRole("button", { name: /column lineage/ });
    // One per query, one per view — a procedure has none.
    expect(buttons).toHaveLength(2);
    fireEvent.click(buttons[1]);
    expect(screen.getByText("who")).toBeInTheDocument();
    expect(screen.getByText(/mystery\.who/)).toBeInTheDocument();
    expect(screen.getAllByText(/not in the catalog/).length).toBeGreaterThan(0);
  });

  it("shows a failed scan's error", () => {
    mockUseProjectLineage.mockReturnValue({
      data: {
        ...LINEAGE,
        routines: [],
        routine_scans: [{ ...LINEAGE.routine_scans[0], status: "failed", error: "connection refused" }],
      },
      isLoading: false,
      error: null,
    });
    renderExplorer();
    expect(screen.getByText(/Last scan failed: connection refused/)).toBeInTheDocument();
  });

  it("opens a routine's definition in a drawer", () => {
    mockUseSourceRoutine.mockReturnValue({
      data: { ...LINEAGE.routines[0], definition: "CREATE PROCEDURE dbo.load_invoices AS SELECT 1" },
      isLoading: false,
      error: null,
    });
    renderExplorer();
    fireEvent.click(screen.getByRole("button", { name: "Definition of dbo.load_invoices()" }));
    expect(mockUseSourceRoutine).toHaveBeenLastCalledWith(5);
    expect(screen.getByText("CREATE PROCEDURE dbo.load_invoices AS SELECT 1")).toBeInTheDocument();
  });

  it("explains each empty section", () => {
    mockUseProjectLineage.mockReturnValue({ data: { kpis: [], queries: [] }, isLoading: false, error: null });
    renderExplorer();
    expect(screen.getByText(/No KPI is linked to a source column yet/)).toBeInTheDocument();
    expect(screen.getByText(/No final SQL query yet/)).toBeInTheDocument();
    expect(screen.getByText(/No data source of this project holds views or stored procedures/)).toBeInTheDocument();
  });

  it("surfaces a load error", () => {
    mockUseProjectLineage.mockReturnValue({ data: undefined, isLoading: false, error: new Error("Nope") });
    renderExplorer();
    expect(screen.getByText("Nope")).toBeInTheDocument();
  });
});
