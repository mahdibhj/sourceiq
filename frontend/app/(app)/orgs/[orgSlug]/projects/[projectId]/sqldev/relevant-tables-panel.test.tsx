import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { RelevantTablesPanel } from "./relevant-tables-panel";

const mockUseQueryExec = vi.fn();
const mockUseTables = vi.fn();

vi.mock("@/hooks/useSqldev", () => ({
  useQueryExec: (...args: unknown[]) => mockUseQueryExec(...args),
  useUpdateQueryExec: () => ({ mutate: vi.fn(), isPending: false }),
  useSuggestQueryExecTables: () => ({ mutateAsync: vi.fn(), isPending: false }),
}));

vi.mock("@/hooks/useCatalog", () => ({
  useTables: (...args: unknown[]) => mockUseTables(...args),
}));

function queryExec(overrides: Record<string, unknown> = {}) {
  return {
    id: 1,
    datasource: 7,
    relevant_tables: [10],
    relevant_tables_detail: [
      {
        id: 10,
        schema_name: "public",
        table_name: "orders",
        description: "Order headers",
        documentation_status: "ready",
      },
    ],
    ...overrides,
  };
}

describe("RelevantTablesPanel", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    mockUseQueryExec.mockReturnValue({ data: queryExec() });
    mockUseTables.mockReturnValue({ data: [] });
  });

  const explainer = () => screen.queryByText(/Only these tables/);

  describe("the explainer toggle", () => {
    it("shows the paragraph by default and hides it on click", () => {
      render(<RelevantTablesPanel queryExecId={1} projectId={1} />);
      expect(explainer()).toBeInTheDocument();

      fireEvent.click(screen.getByRole("button", { name: /Hide what relevant tables are for/ }));
      expect(explainer()).not.toBeInTheDocument();
    });

    it("remembers that it was hidden across a remount", () => {
      const { unmount } = render(<RelevantTablesPanel queryExecId={1} projectId={1} />);
      fireEvent.click(screen.getByRole("button", { name: /Hide what relevant tables are for/ }));
      unmount();

      render(<RelevantTablesPanel queryExecId={1} projectId={1} />);
      expect(explainer()).not.toBeInTheDocument();
    });
  });

  describe("inserting a table into the query", () => {
    it("double-clicking a table inserts its qualified name", () => {
      const onInsert = vi.fn();
      render(<RelevantTablesPanel queryExecId={1} projectId={1} onInsert={onInsert} />);

      fireEvent.doubleClick(screen.getByText("public.orders"));
      expect(onInsert).toHaveBeenCalledWith("public.orders");
    });

    it("carries the qualified name as text/plain when dragged", () => {
      render(<RelevantTablesPanel queryExecId={1} projectId={1} onInsert={vi.fn()} />);
      const row = screen.getByTitle(/drag to insert/);
      const setData = vi.fn();

      fireEvent.dragStart(row, { dataTransfer: { setData, effectAllowed: "none" } });

      // text/plain specifically: it's what CodeMirror's own drop handler reads.
      expect(setData).toHaveBeenCalledWith("text/plain", "public.orders");
    });

    it("offers neither affordance when no editor is mounted to insert into", () => {
      render(<RelevantTablesPanel queryExecId={1} projectId={1} />);

      expect(screen.queryByTitle(/drag to insert/)).not.toBeInTheDocument();
      // React serialises `draggable={false}` as draggable="false", so the row
      // is still matched by [draggable] — the value is what matters.
      expect(screen.getByText("public.orders").closest("[draggable]")).toHaveAttribute("draggable", "false");
      expect(explainer()).not.toHaveTextContent("Drag a table");
    });
  });

  it("still shows the remove button, which must not trigger an insert", () => {
    const onInsert = vi.fn();
    render(<RelevantTablesPanel queryExecId={1} projectId={1} onInsert={onInsert} />);

    fireEvent.click(screen.getByRole("button", { name: "Remove public.orders" }));
    expect(onInsert).not.toHaveBeenCalled();
  });
});
