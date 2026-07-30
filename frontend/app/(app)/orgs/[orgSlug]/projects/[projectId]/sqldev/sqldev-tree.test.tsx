import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { QueryExecListItem } from "@/types/sqldev";
import { SqldevTree } from "./sqldev-tree";

const mockUseQueryExecs = vi.fn();
const mockArchiveQueryExec = { mutateAsync: vi.fn(), isPending: false };
const mockUnarchiveQueryExec = { mutateAsync: vi.fn(), isPending: false };
const mockOpenQueryExec = vi.fn();
const mockCloseTab = vi.fn();

vi.mock("@/hooks/useSqldev", () => ({
  useQueryExecs: (...args: unknown[]) => mockUseQueryExecs(...args),
  useArchiveQueryExec: () => mockArchiveQueryExec,
  useUnarchiveQueryExec: () => mockUnarchiveQueryExec,
}));

vi.mock("@/stores/sqldev-tabs", () => ({
  useSqldevTabsStore: (
    selector: (state: {
      openQueryExec: typeof mockOpenQueryExec;
      closeTab: typeof mockCloseTab;
      activeId: number | null;
    }) => unknown
  ) => selector({ openQueryExec: mockOpenQueryExec, closeTab: mockCloseTab, activeId: null }),
}));

// NewQueryDialog pulls in a datasource picker unrelated to what
// this test exercises.
vi.mock("./new-query-dialog", () => ({
  NewQueryDialog: () => null,
}));

function item(overrides: Partial<QueryExecListItem> = {}): QueryExecListItem {
  return {
    id: 1,
    project: 1,
    datasource: 1,
    datasource_name: "Sales DB",
    table_seq: 1,
    status: "draft",
    is_archived: false,
    archived_at: null,
    updated_at: "2026-01-01T00:00:00Z",
    ...overrides,
  };
}

describe("SqldevTree — archiving", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockArchiveQueryExec.mutateAsync = vi.fn();
    mockUnarchiveQueryExec.mutateAsync = vi.fn();
  });

  it("archives a worksheet from the active tree without opening it", async () => {
    mockUseQueryExecs.mockReturnValue({ data: [item()], isLoading: false });
    mockArchiveQueryExec.mutateAsync.mockResolvedValue(undefined);

    render(<SqldevTree projectId={1} />);
    fireEvent.click(screen.getByRole("button", { name: "Archive Query 1" }));

    await waitFor(() => expect(mockArchiveQueryExec.mutateAsync).toHaveBeenCalledWith(1));
    expect(mockOpenQueryExec).not.toHaveBeenCalled();
    // The worksheet no longer has its own Archive button to close the tab.
    expect(mockCloseTab).toHaveBeenCalledWith(1);
  });

  it("switches to the Archived view and unarchives a worksheet", async () => {
    mockUseQueryExecs.mockImplementation((_projectId: number, options?: { archived?: boolean }) => {
      if (options?.archived) {
        return {
          data: [item({ id: 2, is_archived: true, archived_at: "2026-01-05T00:00:00Z" })],
          isLoading: false,
        };
      }
      return { data: [item()], isLoading: false };
    });

    render(<SqldevTree projectId={1} />);
    fireEvent.click(screen.getByRole("button", { name: "Archived" }));

    expect(await screen.findByText("Query 1 - Sales DB")).toBeInTheDocument();
    // "+ New" is a third segment of the toggle now, so it stays reachable
    // from the Archived view too.
    expect(screen.getByRole("button", { name: "New query" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Unarchive" }));
    await waitFor(() => expect(mockUnarchiveQueryExec.mutateAsync).toHaveBeenCalledWith(2));
  });

  it("shows an error message when archiving fails", async () => {
    mockUseQueryExecs.mockReturnValue({ data: [item()], isLoading: false });
    mockArchiveQueryExec.mutateAsync.mockRejectedValue(new Error("Failed to archive worksheet."));

    render(<SqldevTree projectId={1} />);
    fireEvent.click(screen.getByRole("button", { name: "Archive Query 1" }));

    expect(await screen.findByText("Failed to archive worksheet.")).toBeInTheDocument();
  });
});

describe("SqldevTree — collapsible datasource groups (SQL_DEV.md §17)", () => {
  // Three datasources, each with its own sequence — "Query 1" legitimately appears
  // in all three.
  const sales = { datasource: 1, datasource_name: "Sales DB" };
  const crm = { datasource: 2, datasource_name: "CRM" };
  const erp = { datasource: 3, datasource_name: "ERP" };
  const rows = [
    item({ id: 1, ...sales, table_seq: 1 }),
    item({ id: 2, ...sales, table_seq: 2 }),
    item({ id: 3, ...crm, table_seq: 1 }),
    item({ id: 4, ...erp, table_seq: 1 }),
  ];

  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    mockUseQueryExecs.mockReturnValue({ data: rows, isLoading: false });
  });

  function group(name: string) {
    return screen.getByRole("button", { name: new RegExp(`^${name}`) });
  }

  it("names each worksheet 'Qn' within its own datasource", () => {
    render(<SqldevTree projectId={1} />);

    expect(screen.getAllByRole("button", { name: "Query 1" })).toHaveLength(3); // one per group
    expect(screen.getByRole("button", { name: "Query 2" })).toBeInTheDocument();
    // The group header directly above the row names the datasource.
    expect(screen.getByText("Sales DB")).toBeInTheDocument();
    expect(screen.getByText("CRM")).toBeInTheDocument();
    expect(screen.getByText("ERP")).toBeInTheDocument();
  });

  it("keeps two datasources sharing a name in separate groups", () => {
    mockUseQueryExecs.mockReturnValue({
      data: [item({ id: 1, ...sales }), item({ id: 2, datasource: 9, datasource_name: "Sales DB" })],
      isLoading: false,
    });
    render(<SqldevTree projectId={1} />);

    expect(screen.getAllByText("Sales DB")).toHaveLength(2);
  });

  it("starts expanded and collapses a group when its header is clicked", () => {
    render(<SqldevTree projectId={1} />);
    expect(group("Sales DB")).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("button", { name: "Archive Query 2" })).toBeInTheDocument();

    fireEvent.click(group("Sales DB"));

    expect(group("Sales DB")).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("button", { name: "Archive Query 2" })).not.toBeInTheDocument();
    // Other groups are left alone by a manual toggle.
    expect(group("CRM")).toHaveAttribute("aria-expanded", "true");
  });

  it("collapses every other group when a query is opened", () => {
    render(<SqldevTree projectId={1} />);

    fireEvent.click(screen.getByRole("button", { name: "Query 2" }));

    expect(mockOpenQueryExec).toHaveBeenCalledWith(2);
    expect(group("Sales DB")).toHaveAttribute("aria-expanded", "true");
    expect(group("CRM")).toHaveAttribute("aria-expanded", "false");
    expect(group("ERP")).toHaveAttribute("aria-expanded", "false");
  });

  it("remembers expanded/collapsed groups per project", () => {
    render(<SqldevTree projectId={1} />);
    fireEvent.click(group("Sales DB"));
    cleanup();

    render(<SqldevTree projectId={1} />);
    expect(group("Sales DB")).toHaveAttribute("aria-expanded", "false");
    cleanup();

    // A different project starts from its own (empty) state.
    render(<SqldevTree projectId={2} />);
    expect(group("Sales DB")).toHaveAttribute("aria-expanded", "true");
  });

  it("filters the tree as you type, matching datasources and query names", () => {
    render(<SqldevTree projectId={1} />);
    const box = screen.getByPlaceholderText("Search datasources or queries…");

    // A datasource's name keeps its whole group.
    fireEvent.change(box, { target: { value: "sales" } });
    expect(screen.getByText("Sales DB")).toBeInTheDocument();
    expect(screen.queryByText("CRM")).not.toBeInTheDocument();
    expect(screen.queryByText("ERP")).not.toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: /^Query \d$/ })).toHaveLength(2);

    // A query's own name narrows within it.
    fireEvent.change(box, { target: { value: "query 2" } });
    expect(screen.getAllByRole("button", { name: /^Query \d$/ }).map((n) => n.textContent)).toEqual(["Query 2"]);

    fireEvent.change(box, { target: { value: "nothing" } });
    expect(screen.getByText("No queries match “nothing”.")).toBeInTheDocument();
  });

  it("shows a collapsed group's matches while searching", () => {
    render(<SqldevTree projectId={1} />);
    fireEvent.click(group("Sales DB"));
    expect(screen.queryByRole("button", { name: "Query 2" })).not.toBeInTheDocument();

    fireEvent.change(screen.getByPlaceholderText("Search datasources or queries…"), { target: { value: "sales" } });
    expect(screen.getByRole("button", { name: "Query 2" })).toBeInTheDocument();
  });

  it("lists a group's queries in name order, not the API's most-recent-first", () => {
    mockUseQueryExecs.mockReturnValue({
      data: [
        item({ id: 20, table_seq: 3 }),
        item({ id: 21, table_seq: 1 }),
        item({ id: 22, table_seq: 2 }),
      ],
      isLoading: false,
    });
    render(<SqldevTree projectId={1} />);

    const names = screen.getAllByRole("button", { name: /^Query \d$/ }).map((node) => node.textContent);
    expect(names).toEqual(["Query 1", "Query 2", "Query 3"]);
  });
});
