import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ApiEndpoint, DataSource } from "@/types/datasource";
import { EndpointsPanel } from "./endpoints-panel";

const mockUseApiEndpoints = vi.fn();
const discover = { mutate: vi.fn(), reset: vi.fn(), data: undefined as unknown, isPending: false, error: null };
const bulkCreate = {
  mutate: vi.fn(),
  reset: vi.fn(),
  isPending: false,
  isSuccess: false,
  error: null,
  data: undefined,
};
const save = { mutateAsync: vi.fn(), isPending: false };
const tryEndpoint = { mutate: vi.fn(), isPending: false, error: null, data: undefined as unknown };
const remove = { mutate: vi.fn() };

vi.mock("@/hooks/useApiEndpoints", () => ({
  useApiEndpoints: (...args: unknown[]) => mockUseApiEndpoints(...args),
  useDiscoverApiEndpoints: () => discover,
  useBulkCreateApiEndpoints: () => bulkCreate,
  useSaveApiEndpoint: () => save,
  useTryApiEndpoint: () => tryEndpoint,
  useDeleteApiEndpoint: () => remove,
}));

function datasource(code: "rest_api" | "odata"): DataSource {
  return {
    id: 7,
    name: "Shop",
    db_type: { id: 3, name: code, code, kind: "api", driver: "http", default_port: 443, is_active: true },
  } as DataSource;
}

function endpoint(overrides: Partial<ApiEndpoint> = {}): ApiEndpoint {
  return {
    id: 1,
    datasource: 7,
    name: "orders",
    group: "api",
    path: "/orders",
    query_params: {},
    records_path: "data",
    pagination: { type: "cursor", cursor_param: "after", cursor_path: "next" },
    primary_key: ["id"],
    incremental_field: "",
    total_path: "",
    odata_entity_type: "",
    source: "manual",
    is_active: true,
    tables: [{ id: 10, schema_name: "api", table_name: "orders", json_path: "" }],
    created_at: "",
    updated_at: "",
    ...overrides,
  };
}

describe("EndpointsPanel", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    discover.data = undefined;
    tryEndpoint.data = undefined;
    mockUseApiEndpoints.mockReturnValue({ data: [endpoint()], isLoading: false, error: null });
  });

  it("lists the endpoints with the tables they feed", () => {
    render(<EndpointsPanel open onOpenChange={() => {}} datasource={datasource("rest_api")} />);
    expect(screen.getByText("api.orders")).toBeInTheDocument();
    expect(screen.getByText("/orders")).toBeInTheDocument();
    expect(screen.getByText("cursor")).toBeInTheDocument();
  });

  it("OData discovery reads $metadata straight away", async () => {
    const user = userEvent.setup();
    render(<EndpointsPanel open onOpenChange={() => {}} datasource={datasource("odata")} />);
    await user.click(screen.getByRole("button", { name: "Discover from $metadata" }));
    expect(discover.mutate).toHaveBeenCalledWith({});
  });

  it("proposals are only created once ticked, and existing ones can't be ticked", async () => {
    const user = userEvent.setup();
    discover.data = {
      warnings: ["1 GET endpoint(s) with path parameters were skipped (not supported yet)."],
      proposals: [
        {
          name: "orders",
          group: "api",
          path: "/orders",
          pagination: { type: "none" },
          source: "openapi",
          summary: "",
          already_exists: true,
        },
        {
          name: "customers",
          group: "api",
          path: "/customers",
          pagination: { type: "none" },
          source: "openapi",
          summary: "List customers",
          already_exists: false,
        },
      ],
    };
    render(<EndpointsPanel open onOpenChange={() => {}} datasource={datasource("rest_api")} />);
    await user.click(screen.getByRole("button", { name: "Import from OpenAPI" }));

    expect(screen.getByText(/path parameters were skipped/)).toBeInTheDocument();
    const [existing, fresh] = screen.getAllByRole("checkbox");
    expect(existing).toBeDisabled();
    expect(screen.getByRole("button", { name: "Add 0 selected" })).toBeDisabled();

    await user.click(fresh);
    await user.click(screen.getByRole("button", { name: "Add 1 selected" }));
    expect(bulkCreate.mutate.mock.calls[0][0]).toEqual([expect.objectContaining({ path: "/customers" })]);
  });

  it("the endpoint form sends the pagination it shows", async () => {
    const user = userEvent.setup();
    save.mutateAsync.mockResolvedValue(endpoint());
    render(<EndpointsPanel open onOpenChange={() => {}} datasource={datasource("rest_api")} />);
    await user.click(screen.getByRole("button", { name: "Edit" }));

    // Its tables are catalogued: the names that make them can't change.
    expect(screen.getByLabelText("Name (becomes the table name)")).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(save.mutateAsync.mock.calls[0][0]).toMatchObject({
      id: 1,
      input: {
        path: "/orders",
        records_path: "data",
        pagination: { type: "cursor", cursor_param: "after", cursor_path: "next" },
        primary_key: ["id"],
      },
    });
  });

  it("Try shows the detected records path and can use it", async () => {
    const user = userEvent.setup();
    tryEndpoint.data = {
      ok: true,
      records: [{ id: 1 }],
      raw: '{"results": [{"id": 1}]}',
      raw_truncated: false,
      detected_records_path: "results",
      tables: [
        {
          name: "preview",
          json_path: "",
          columns: [{ name: "id", data_type: "bigint", nullable: false, is_primary_key: true, path: "id" }],
        },
      ],
      pagination: {
        pages_read: 1,
        complete: true,
        hints: ["The response has a 'next' URL — try next_url pagination with next_path 'next'."],
      },
      stats: { requests: 1, records: 1, bytes: 30, elapsed_ms: 12 },
    };
    render(<EndpointsPanel open onOpenChange={() => {}} datasource={datasource("rest_api")} />);
    await user.click(screen.getByRole("button", { name: "Add endpoint" }));

    expect(screen.getByText(/nothing is sent to an AI provider/)).toBeInTheDocument();
    expect(screen.getByText(/try next_url pagination/)).toBeInTheDocument();
    expect(screen.getByText("id (bigint, key)")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Use it" }));
    expect(screen.getByLabelText(/Records path/)).toHaveValue("results");
  });
});
