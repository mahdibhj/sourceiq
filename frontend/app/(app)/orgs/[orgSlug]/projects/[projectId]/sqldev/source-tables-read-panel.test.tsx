import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { QueryExecLineage } from "@/types/sqldev";
import { SourceTablesReadPanel } from "./source-tables-read-panel";

const mockUseQueryExec = vi.fn();
const mockUseQueryExecLineage = vi.fn();

vi.mock("next/navigation", () => ({
  useParams: () => ({ orgSlug: "acme", projectId: "3" }),
}));

vi.mock("@/hooks/useSqldev", () => ({
  useQueryExec: (...args: unknown[]) => mockUseQueryExec(...args),
  useQueryExecLineage: (...args: unknown[]) => mockUseQueryExecLineage(...args),
}));

function lineage(overrides: Partial<QueryExecLineage> = {}): QueryExecLineage {
  return {
    tables: [],
    unresolved: [],
    ambiguous: [],
    columns: [],
    column_lineage: { status: "empty", error: "", warnings: [] },
    ...overrides,
  };
}

describe("SourceTablesReadPanel", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockUseQueryExec.mockReturnValue({ data: { id: 1, source_sql: "SELECT * FROM sales.orders" } });
  });

  it("keys the lineage on the worksheet's current SQL", () => {
    mockUseQueryExecLineage.mockReturnValue({ data: lineage(), isLoading: false, error: null });
    render(<SourceTablesReadPanel queryExecId={1} projectId={3} />);

    expect(mockUseQueryExecLineage).toHaveBeenCalledWith(1, "SELECT * FROM sales.orders");
  });

  it("links each resolved table to the catalog's openTable deep link", () => {
    mockUseQueryExecLineage.mockReturnValue({
      data: lineage({
        tables: [
          { id: 9, schema_name: "sales", table_name: "orders", reference: "sales.orders" },
          { id: 12, schema_name: "sales", table_name: "customers", reference: "customers" },
        ],
      }),
      isLoading: false,
      error: null,
    });
    render(<SourceTablesReadPanel queryExecId={1} projectId={3} />);

    expect(screen.getByRole("link", { name: "sales.orders" })).toHaveAttribute(
      "href",
      "/orgs/acme/projects/3/catalog?openTable=9"
    );
    expect(screen.getByRole("link", { name: "sales.customers" })).toHaveAttribute(
      "href",
      "/orgs/acme/projects/3/catalog?openTable=12"
    );
  });

  it("lists unresolved and ambiguous references as plain notes, not links", () => {
    mockUseQueryExecLineage.mockReturnValue({
      data: lineage({ unresolved: ["tmp_staging"], ambiguous: ["orders"] }),
      isLoading: false,
      error: null,
    });
    render(<SourceTablesReadPanel queryExecId={1} projectId={3} />);

    expect(screen.getByText("This SQL reads no catalogued table.")).toBeInTheDocument();
    expect(screen.getByText("tmp_staging")).toBeInTheDocument();
    expect(screen.getByText("orders")).toBeInTheDocument();
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });

  it("says there is no SQL yet instead of loading forever", () => {
    mockUseQueryExec.mockReturnValue({ data: { id: 1, source_sql: "" } });
    mockUseQueryExecLineage.mockReturnValue({ data: undefined, isLoading: false, error: null });
    render(<SourceTablesReadPanel queryExecId={1} projectId={3} />);

    expect(screen.getByText("No SQL yet.")).toBeInTheDocument();
  });

  it("surfaces a failed parse", () => {
    mockUseQueryExecLineage.mockReturnValue({
      data: undefined,
      isLoading: false,
      error: new Error("Failed to load the tables this query reads."),
    });
    render(<SourceTablesReadPanel queryExecId={1} projectId={3} />);

    expect(screen.getByText("Failed to load the tables this query reads.")).toBeInTheDocument();
  });

  it("shows each output column with the source columns it comes from", () => {
    mockUseQueryExecLineage.mockReturnValue({
      data: lineage({
        tables: [{ id: 9, schema_name: "sales", table_name: "orders", reference: "sales.orders" }],
        columns: [
          {
            output: "total",
            transformation: "derived",
            sources: [
              {
                status: "resolved",
                reference: "sales.orders.amount",
                table_id: 9,
                table: "sales.orders",
                column_id: 90,
                column: "amount",
              },
            ],
          },
          {
            output: "id",
            transformation: "direct",
            sources: [
              { status: "ambiguous", reference: "id", table_id: null, table: null, column_id: null, column: null },
            ],
          },
        ],
        column_lineage: { status: "partial", error: "", warnings: [] },
      }),
      isLoading: false,
      error: null,
    });
    render(<SourceTablesReadPanel queryExecId={1} projectId={3} />);

    expect(screen.getByText("Columns")).toBeInTheDocument();
    expect(screen.getByText("total")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "sales.orders.amount" })).toHaveAttribute(
      "href",
      "/orgs/acme/projects/3/catalog?openTable=9"
    );
    expect(screen.getByText("derived")).toBeInTheDocument();
    expect(screen.getByText(/matches several catalogued columns/)).toBeInTheDocument();
  });

  it("says when the columns could not be traced and keeps the tables", () => {
    mockUseQueryExecLineage.mockReturnValue({
      data: lineage({
        tables: [{ id: 9, schema_name: "sales", table_name: "orders", reference: "sales.orders" }],
        column_lineage: { status: "failed", error: "Could not parse the SQL: boom", warnings: [] },
      }),
      isLoading: false,
      error: null,
    });
    render(<SourceTablesReadPanel queryExecId={1} projectId={3} />);

    expect(screen.getByRole("link", { name: "sales.orders" })).toBeInTheDocument();
    expect(screen.getByText(/Column lineage unavailable: Could not parse the SQL: boom/)).toBeInTheDocument();
  });
});
