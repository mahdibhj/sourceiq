import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { LLMCallLog } from "@/types/llm";
import { AILogs } from "./ai-logs";

const mockListLLMLogs = vi.fn();
const mockListLLMLogFilterOptions = vi.fn();

vi.mock("@/lib/actions/llm", () => ({
  listLLMLogs: (...args: unknown[]) => mockListLLMLogs(...args),
  listLLMLogFilterOptions: (...args: unknown[]) => mockListLLMLogFilterOptions(...args),
}));

function log(overrides: Partial<LLMCallLog> = {}): LLMCallLog {
  return {
    id: 1,
    task_name: "narrate_table",
    provider: "claude",
    model: "claude-sonnet-4-5",
    scope_type: "table",
    scope_id: 9,
    scope_name: "public.orders",
    scope_url: "/orgs/acme/projects/3/catalog?openTable=9",
    prompt: "describe this table",
    response: "It stores orders.",
    status: "success",
    error_message: "",
    prompt_tokens: 100,
    completion_tokens: 20,
    duration_ms: 812,
    triggered_by_username: "alice",
    created_at: "2026-01-01T00:00:00Z",
    ...overrides,
  };
}

describe("AILogs", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockListLLMLogFilterOptions.mockResolvedValue({
      ok: true,
      data: { task_names: ["narrate_table", "suggest_lineage"], triggered_by: [{ id: 1, username: "alice" }] },
    });
    mockListLLMLogs.mockResolvedValue({ ok: true, data: { count: 1, next: null, previous: null, results: [log()] } });
  });

  it("shows an empty state when there are no logs and no active filters", async () => {
    mockListLLMLogs.mockResolvedValue({ ok: true, data: { count: 0, next: null, previous: null, results: [] } });
    render(<AILogs projectId={3} logs={[]} />);
    expect(await screen.findByText("No AI calls logged yet for this project.")).toBeInTheDocument();
  });

  it("renders the scope as a clickable link that opens in a new tab, using the resolved name not the raw id", async () => {
    render(<AILogs projectId={3} logs={[log()]} />);
    await waitFor(() => expect(mockListLLMLogs).toHaveBeenCalled());
    const link = screen.getByRole("link", { name: "public.orders" });
    expect(link).toHaveAttribute("href", "/orgs/acme/projects/3/catalog?openTable=9");
    expect(link).toHaveAttribute("target", "_blank");
    expect(screen.queryByText("table #9")).not.toBeInTheDocument();
  });

  it("falls back to a non-clickable label when scope_url is missing (e.g. the target was deleted)", async () => {
    mockListLLMLogs.mockResolvedValue({
      ok: true,
      data: { count: 1, next: null, previous: null, results: [log({ scope_url: null, scope_name: null })] },
    });
    render(<AILogs projectId={3} logs={[log({ scope_url: null, scope_name: null })]} />);
    await waitFor(() => expect(mockListLLMLogs).toHaveBeenCalled());
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
    expect(screen.getByText("table #9 (deleted)")).toBeInTheDocument();
  });

  it("clicking a row opens the prompt/response dialog, but clicking the scope link does not", async () => {
    render(<AILogs projectId={3} logs={[log()]} />);
    await waitFor(() => expect(mockListLLMLogs).toHaveBeenCalled());

    fireEvent.click(screen.getByRole("link", { name: "public.orders" }));
    expect(screen.queryByText("describe this table")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("cell", { name: "narrate_table" }));
    expect(screen.getByText("describe this table")).toBeInTheDocument();
    expect(screen.getByText("It stores orders.")).toBeInTheDocument();
  });

  it("re-fetches with the selected task when the Task filter changes", async () => {
    render(<AILogs projectId={3} logs={[log()]} />);
    await waitFor(() => expect(mockListLLMLogFilterOptions).toHaveBeenCalledWith(3));
    // The options arrive after the call resolves; changing a <select> to a
    // value it doesn't list yet is silently ignored.
    await waitFor(() =>
      expect(screen.getByDisplayValue("All tasks").querySelector('option[value="suggest_lineage"]')).not.toBeNull()
    );

    fireEvent.change(screen.getByDisplayValue("All tasks"), { target: { value: "suggest_lineage" } });

    await waitFor(() =>
      expect(mockListLLMLogs).toHaveBeenCalledWith(3, expect.objectContaining({ task_name: "suggest_lineage" }))
    );
  });

  it("re-fetches with the selected status when the Status filter changes", async () => {
    render(<AILogs projectId={3} logs={[log()]} />);

    fireEvent.change(screen.getByDisplayValue("All"), { target: { value: "failure" } });

    await waitFor(() =>
      expect(mockListLLMLogs).toHaveBeenCalledWith(3, expect.objectContaining({ status: "failure" }))
    );
  });

  it("shows a Clear filters affordance only once a filter is active", async () => {
    render(<AILogs projectId={3} logs={[log()]} />);
    expect(screen.queryByText("Clear filters")).not.toBeInTheDocument();

    fireEvent.change(screen.getByDisplayValue("All"), { target: { value: "failure" } });
    expect(await screen.findByText("Clear filters")).toBeInTheDocument();

    fireEvent.click(screen.getByText("Clear filters"));
    await waitFor(() => expect(mockListLLMLogs).toHaveBeenLastCalledWith(3, {}));
  });
});
