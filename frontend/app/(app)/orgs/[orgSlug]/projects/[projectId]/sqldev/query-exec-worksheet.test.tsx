import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { QueryExec } from "@/types/sqldev";
import { QueryExecWorksheet, type SqlInsertHandle } from "./query-exec-worksheet";

const mockUseQueryExec = vi.fn();
const previewMutation = { mutateAsync: vi.fn(), isPending: false };
const updateMutation = { mutate: vi.fn(), mutateAsync: vi.fn() };
const finalizeMutation = { mutate: vi.fn(), isPending: false };

// Stubbed so a test can hold `editorRef` itself: the real CodeMirror wrapper
// is a forwardRef, so mounting it overwrites whatever the caller put in that
// ref with its own handle. Nothing here inspects the editor's internals — the
// Studio tests below assert on pane geometry and toolbar wiring.
vi.mock("./studio-sql-editor", () => ({
  // Renders the SQL as text, like CodeMirror does — not as a form control,
  // which is the distinction the "Studio shows no plain textarea" test rests
  // on.
  StudioSqlEditor: ({ value }: { value: string }) => <div data-testid="studio-editor">{value}</div>,
}));

vi.mock("@/hooks/useSqldev", () => ({
  useQueryExec: (...args: unknown[]) => mockUseQueryExec(...args),
  usePreviewQueryExec: () => previewMutation,
  useUpdateQueryExec: () => updateMutation,
  useFinalizeQueryExec: () => finalizeMutation,
}));

function queryExec(overrides: Partial<QueryExec> = {}): QueryExec {
  return {
    id: 1,
    project: 1,
    datasource: 1,
    datasource_name: "Sales DB",
    dialect_code: "postgresql",
    dialect_name: "PostgreSQL",
    table_seq: 1,
    llm_provider: "claude",
    prompt: "Get all orders from last month",
    source_sql: "SELECT * FROM orders",
    status: "generated",
    preview_sample: null,
    execution_log: "",
    executed_at: null,
    can_finalize: true,
    relevant_tables: [],
    relevant_tables_detail: [],
    messages: [{ id: 1, role: "assistant", content: "Here you go", created_at: "2026-01-01T00:00:00Z" }],
    is_archived: false,
    archived_at: null,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    ...overrides,
  };
}

describe("QueryExecWorksheet — status-gated buttons", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    finalizeMutation.isPending = false;
  });

  it("shows a hint instead of the SQL editor when there are no messages yet, not the action buttons", () => {
    mockUseQueryExec.mockReturnValue({
      data: queryExec({ messages: [], source_sql: "" }),
      isLoading: false,
    });
    render(<QueryExecWorksheet queryExecId={1} projectId={1} />);
    expect(screen.getByText(/Switch the left panel to/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Mark as final" })).not.toBeInTheDocument();
  });

  it("enables Mark as final when can_finalize is true and the SQL hasn't been edited", () => {
    mockUseQueryExec.mockReturnValue({ data: queryExec({ can_finalize: true }), isLoading: false });
    render(<QueryExecWorksheet queryExecId={1} projectId={1} />);
    expect(screen.getByRole("button", { name: "Mark as final" })).toBeEnabled();
  });

  it("disables Mark as final when can_finalize is false", () => {
    mockUseQueryExec.mockReturnValue({ data: queryExec({ can_finalize: false }), isLoading: false });
    render(<QueryExecWorksheet queryExecId={1} projectId={1} />);
    expect(screen.getByRole("button", { name: "Mark as final" })).toBeDisabled();
  });

  it("disables Mark as final once the source SQL is edited (dirty), even if can_finalize is true", () => {
    mockUseQueryExec.mockReturnValue({ data: queryExec({ can_finalize: true }), isLoading: false });
    render(<QueryExecWorksheet queryExecId={1} projectId={1} />);

    const textarea = screen.getByDisplayValue("SELECT * FROM orders");
    fireEvent.change(textarea, { target: { value: "SELECT * FROM orders WHERE 1=1" } });

    expect(screen.getByRole("button", { name: "Mark as final" })).toBeDisabled();
  });

});

describe("QueryExecWorksheet — SQL Studio mode", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    finalizeMutation.isPending = false;
  });

  it("renders the syntax-highlighted editor (not a plain textarea) and shows the SQL as text", () => {
    mockUseQueryExec.mockReturnValue({ data: queryExec(), isLoading: false });
    const { container } = render(<QueryExecWorksheet queryExecId={1} projectId={1} mode="studio" />);

    expect(screen.queryByDisplayValue("SELECT * FROM orders")).not.toBeInTheDocument();
    expect(container.textContent).toContain("SELECT");
    expect(container.textContent).toContain("FROM");
    expect(container.textContent).toContain("orders");
  });

  it("relabels the run action to Run and shows a Format SQL button", () => {
    mockUseQueryExec.mockReturnValue({ data: queryExec(), isLoading: false });
    render(<QueryExecWorksheet queryExecId={1} projectId={1} mode="studio" />);

    expect(screen.getByRole("button", { name: "Run ▶" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Preview" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Format SQL" })).toBeInTheDocument();
  });

  it("shows Comment, Indent, and Outdent buttons", () => {
    mockUseQueryExec.mockReturnValue({ data: queryExec({ status: "final" }), isLoading: false });
    render(<QueryExecWorksheet queryExecId={1} projectId={1} mode="studio" />);

    expect(screen.getByRole("button", { name: "Comment" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Indent" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Outdent" })).toBeInTheDocument();
  });

  it("shows the editor even with no messages/source yet — Studio mode has no 'switch to Chat' gate", () => {
    mockUseQueryExec.mockReturnValue({ data: queryExec({ messages: [], source_sql: "" }), isLoading: false });
    render(<QueryExecWorksheet queryExecId={1} projectId={1} mode="studio" />);

    expect(screen.queryByText(/Switch the left panel to/)).not.toBeInTheDocument();
    expect(screen.getByText("Source SQL (PostgreSQL)")).toBeInTheDocument();
  });

  it("normal mode is unaffected by default — still the plain textarea, still labeled Preview", () => {
    mockUseQueryExec.mockReturnValue({ data: queryExec(), isLoading: false });
    render(<QueryExecWorksheet queryExecId={1} projectId={1} />);

    expect(screen.getByDisplayValue("SELECT * FROM orders")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Preview" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Format SQL" })).not.toBeInTheDocument();
  });

  it("relabels Mark as final to Save, and drops Save edits", () => {
    mockUseQueryExec.mockReturnValue({ data: queryExec({ can_finalize: true, status: "final" }), isLoading: false });
    render(<QueryExecWorksheet queryExecId={1} projectId={1} mode="studio" />);

    expect(screen.getByRole("button", { name: "Save" })).toBeEnabled();
    expect(screen.queryByRole("button", { name: "Mark as final" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save edits" })).not.toBeInTheDocument();
  });

  it("keeps Normal mode's Mark as final button intact", () => {
    mockUseQueryExec.mockReturnValue({ data: queryExec({ can_finalize: true, status: "final" }), isLoading: false });
    render(<QueryExecWorksheet queryExecId={1} projectId={1} />);

    expect(screen.getByRole("button", { name: "Mark as final" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save" })).not.toBeInTheDocument();
  });
});

describe("QueryExecWorksheet — no worksheet header (SQL_DEV.md §17.4)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockUseQueryExec.mockReturnValue({
      data: queryExec({ status: "final" }),
      isLoading: false,
    });
  });

  it("shows no name/datasource/status line, select or Archive above the editor", () => {
    render(<QueryExecWorksheet queryExecId={1} projectId={1} />);

    // The tab bar names the worksheet and the tree carries status + Archive.
    expect(screen.queryByText("Query 1")).not.toBeInTheDocument();
    expect(screen.queryByText(/Sales DB/)).not.toBeInTheDocument();
    expect(screen.queryByText("final")).not.toBeInTheDocument();
    expect(screen.queryByRole("combobox")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Archive" })).not.toBeInTheDocument();
    // The editor itself is untouched — the dialect still rides on its label.
    expect(screen.getByText("Source SQL (PostgreSQL)")).toBeInTheDocument();
  });
});

describe("QueryExecWorksheet — SQL Studio editor/results splitter", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    mockUseQueryExec.mockReturnValue({ data: queryExec(), isLoading: false });
    // jsdom lays nothing out, so the pane would measure 0 high and every drag
    // would clamp straight to the minimum. Give it a plausible height.
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockReturnValue({
      height: 800,
      width: 900,
      top: 0,
      left: 0,
      right: 900,
      bottom: 800,
      x: 0,
      y: 0,
      toJSON: () => ({}),
    } as DOMRect);
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  function splitter() {
    return screen.getByRole("separator", { name: "Resize SQL editor" });
  }

  function editorPaneHeight(container: HTMLElement): string | undefined {
    return container.querySelector<HTMLElement>("[style*='height']")?.style.height;
  }

  it("is Studio-only — Normal mode has no splitter and no fixed editor height", () => {
    const { container } = render(<QueryExecWorksheet queryExecId={1} projectId={1} />);

    expect(screen.queryByRole("separator", { name: "Resize SQL editor" })).not.toBeInTheDocument();
    expect(editorPaneHeight(container)).toBeUndefined();
  });

  it("starts at the default editor height", () => {
    const { container } = render(<QueryExecWorksheet queryExecId={1} projectId={1} mode="studio" />);

    expect(splitter()).toBeInTheDocument();
    expect(editorPaneHeight(container)).toBe("340px");
  });

  it("restores the last dragged height on mount", () => {
    localStorage.setItem("sqldev-studio-editor-height", "480");

    const { container } = render(<QueryExecWorksheet queryExecId={1} projectId={1} mode="studio" />);

    expect(editorPaneHeight(container)).toBe("480px");
  });

  it("resizes the editor pane on drag and remembers the result", () => {
    const { container } = render(<QueryExecWorksheet queryExecId={1} projectId={1} mode="studio" />);

    fireEvent.mouseDown(splitter(), { clientY: 400 });
    fireEvent.mouseMove(window, { clientY: 200 });
    fireEvent.mouseUp(window);

    // Dragged 200px up from the 340px default, clamped at the 120px minimum.
    expect(editorPaneHeight(container)).toBe("140px");
    expect(localStorage.getItem("sqldev-studio-editor-height")).toBe("140");
  });

  it("stops shrinking the editor at the minimum height", () => {
    const { container } = render(<QueryExecWorksheet queryExecId={1} projectId={1} mode="studio" />);

    fireEvent.mouseDown(splitter(), { clientY: 400 });
    fireEvent.mouseMove(window, { clientY: -2000 });
    fireEvent.mouseUp(window);

    expect(editorPaneHeight(container)).toBe("120px");
  });

  it("always leaves room for the results pane when dragged all the way down", () => {
    const { container } = render(<QueryExecWorksheet queryExecId={1} projectId={1} mode="studio" />);

    fireEvent.mouseDown(splitter(), { clientY: 400 });
    fireEvent.mouseMove(window, { clientY: 4000 });
    fireEvent.mouseUp(window);

    // 800px pane − the 140px reserved for the results toolbar and grid.
    expect(editorPaneHeight(container)).toBe("660px");
  });
});

describe("QueryExecWorksheet — inserting a table from the context rail", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockUseQueryExec.mockReturnValue({ data: queryExec({ source_sql: "SELECT * FROM " }), isLoading: false });
  });

  const sourceTextarea = () => screen.getAllByRole("textbox")[0] as HTMLTextAreaElement;

  it("splices the text in at the caret and leaves the caret after it", () => {
    const ref = { current: null } as React.RefObject<SqlInsertHandle | null>;
    render(<QueryExecWorksheet queryExecId={1} projectId={1} sqlInsertRef={ref} />);

    const textarea = sourceTextarea();
    textarea.setSelectionRange(14, 14); // end of "SELECT * FROM "
    act(() => ref.current?.insertAtCursor("public.orders"));

    expect(sourceTextarea().value).toBe("SELECT * FROM public.orders");
  });

  it("replaces the selection rather than appending to it", () => {
    const ref = { current: null } as React.RefObject<SqlInsertHandle | null>;
    mockUseQueryExec.mockReturnValue({ data: queryExec({ source_sql: "SELECT * FROM old_name" }), isLoading: false });
    render(<QueryExecWorksheet queryExecId={1} projectId={1} sqlInsertRef={ref} />);

    sourceTextarea().setSelectionRange(14, 22); // "old_name"
    act(() => ref.current?.insertAtCursor("public.orders"));

    expect(sourceTextarea().value).toBe("SELECT * FROM public.orders");
  });

  it("inserts on drop, at the caret the drag left behind", () => {
    render(<QueryExecWorksheet queryExecId={1} projectId={1} />);

    const textarea = sourceTextarea();
    textarea.setSelectionRange(14, 14);
    fireEvent.drop(textarea, { dataTransfer: { getData: () => "public.orders" } });

    expect(sourceTextarea().value).toBe("SELECT * FROM public.orders");
  });

  it("ignores a drop carrying no text instead of clearing the selection", () => {
    render(<QueryExecWorksheet queryExecId={1} projectId={1} />);

    const textarea = sourceTextarea();
    fireEvent.drop(textarea, { dataTransfer: { getData: () => "" } });

    expect(sourceTextarea().value).toBe("SELECT * FROM ");
  });

  it("routes the insert to the CodeMirror editor in Studio mode", () => {
    const insertAtCursor = vi.fn();
    const editorRef = { current: { insertAtCursor, toggleComment: vi.fn(), indent: vi.fn() } };
    const ref = { current: null } as React.RefObject<SqlInsertHandle | null>;

    render(
      <QueryExecWorksheet queryExecId={1} projectId={1} mode="studio" editorRef={editorRef} sqlInsertRef={ref} />
    );
    act(() => ref.current?.insertAtCursor("public.orders"));

    expect(insertAtCursor).toHaveBeenCalledWith("public.orders");
  });
});
