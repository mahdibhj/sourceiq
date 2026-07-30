import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { useSqldevTabsStore } from "@/stores/sqldev-tabs";
import type { QueryExecListItem } from "@/types/sqldev";
import { QueryExecTabs } from "./query-exec-tabs";

const mockUseQueryExecs = vi.fn();

vi.mock("@/hooks/useSqldev", () => ({
  useQueryExecs: (...args: unknown[]) => mockUseQueryExecs(...args),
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

function renderTabs() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <QueryExecTabs projectId={1} />
    </QueryClientProvider>
  );
}

describe("QueryExecTabs", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    useSqldevTabsStore.setState({ projectId: 1, restoredFor: 1, openIds: [], activeId: null });
  });

  it("names each tab 'Qn - datasource', not the prompt", () => {
    mockUseQueryExecs.mockReturnValue({
      data: [item({ id: 4, table_seq: 1 }), item({ id: 9, table_seq: 3, datasource: 2, datasource_name: "CRM" })],
    });
    useSqldevTabsStore.setState({ openIds: [4, 9], activeId: 9 });

    renderTabs();

    expect(screen.getByRole("button", { name: "Query 1 - Sales DB" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Query 3 - CRM" })).toBeInTheDocument();
  });

  it("falls back to the id while the worksheet list hasn't loaded", () => {
    mockUseQueryExecs.mockReturnValue({ data: undefined });
    useSqldevTabsStore.setState({ openIds: [4], activeId: 4 });

    renderTabs();

    expect(screen.getByRole("button", { name: "Query #4" })).toBeInTheDocument();
  });

  it("labels the close button with the tab it closes", () => {
    mockUseQueryExecs.mockReturnValue({ data: [item({ id: 4, table_seq: 2 })] });
    useSqldevTabsStore.setState({ openIds: [4], activeId: 4 });

    renderTabs();

    expect(screen.getByRole("button", { name: "Close Query 2 - Sales DB" })).toBeInTheDocument();
  });
});
