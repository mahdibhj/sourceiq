import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { DataSource } from "@/types/datasource";
import type { OriginSystemMatch } from "@/types/originSystems";
import { OriginSystemPanel } from "./origin-system-panel";

const mockUseOriginSystems = vi.fn();
const mockUseMatch = vi.fn();
const assignMutation = { mutateAsync: vi.fn(), isPending: false };
const unassignMutation = { mutateAsync: vi.fn(), isPending: false };

vi.mock("@/hooks/useOriginSystems", () => ({
  useOriginSystems: () => mockUseOriginSystems(),
  useOriginSystemMatch: (...args: unknown[]) => mockUseMatch(...args),
  useAssignOriginSystem: () => assignMutation,
  useUnassignOriginSystem: () => unassignMutation,
}));

vi.mock("@/app/(app)/origin-systems/origin-systems-admin", () => ({
  OriginSystemLogo: () => <div data-testid="logo" />,
}));

function datasource(overrides: Partial<DataSource> = {}): DataSource {
  return {
    id: 5,
    project: 1,
    db_type: { id: 1, name: "PostgreSQL", code: "postgresql", driver: "psycopg", default_port: 5432, is_active: true },
    name: "Client DB",
    host: "h",
    port: 5432,
    database_name: "db",
    schema_name: null,
    username: "u",
    connection_status: "ok",
    description: "",
    description_source: "",
    ai_description: "",
    last_sync_at: null,
    origin_system: null,
    origin_system_name: null,
    origin_system_has_logo: false,
    origin_system_version: null,
    origin_system_current_version: null,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    ...overrides,
  } as DataSource;
}

function report(overrides: Partial<OriginSystemMatch> = {}): OriginSystemMatch {
  return {
    datasource_tables: 10,
    reference_tables: 12,
    matched_tables: 9,
    matched_columns: 40,
    datasource_columns: 45,
    table_match_percent: 90,
    is_low_match: false,
    schema_mismatches: [],
    schema_mismatch_count: 0,
    unmatched_tables: [],
    unmatched_table_count: 0,
    warning: "",
    ...overrides,
  };
}

describe("OriginSystemPanel", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    assignMutation.isPending = false;
    unassignMutation.isPending = false;
    mockUseOriginSystems.mockReturnValue({
      data: [{ id: 3, name: "SAP Business One", table_count: 12 }],
    });
    mockUseMatch.mockReturnValue({ data: undefined, isFetching: false });
  });

  it("previews the match before anything is written", async () => {
    render(<OriginSystemPanel datasource={datasource()} projectId={1} />);

    await userEvent.selectOptions(screen.getByLabelText("Origin system"), "3");

    // Selecting only runs the dry run — no import fired.
    expect(assignMutation.mutateAsync).not.toHaveBeenCalled();
    expect(mockUseMatch).toHaveBeenCalledWith(5, 3);
  });

  it("warns when the match is low, naming the likely cause", () => {
    mockUseMatch.mockReturnValue({
      data: report({
        matched_tables: 0,
        table_match_percent: 0,
        is_low_match: true,
        schema_mismatches: [{ table: "SBODEMO.OINV", reference_schema: "dbo" }],
        schema_mismatch_count: 1,
        warning: "Only 0% of this datasource's tables matched, but 1 of them exist in the reference under a different schema (dbo).",
      }),
      isFetching: false,
    });
    render(<OriginSystemPanel datasource={datasource()} projectId={1} />);

    expect(screen.getByText("Check the origin system")).toBeInTheDocument();
    expect(screen.getByText(/different schema/)).toBeInTheDocument();
    expect(screen.getByText(/SBODEMO.OINV exists in the reference under dbo/)).toBeInTheDocument();
  });

  it("stays quiet when the match is good", () => {
    mockUseMatch.mockReturnValue({ data: report(), isFetching: false });
    render(<OriginSystemPanel datasource={datasource()} projectId={1} />);

    expect(screen.getByText(/9\/10 tables matched \(90%\)/)).toBeInTheDocument();
    expect(screen.queryByText("Check the origin system")).not.toBeInTheDocument();
  });

  it("imports and reports what was written", async () => {
    mockUseMatch.mockReturnValue({ data: report(), isFetching: false });
    assignMutation.mutateAsync.mockResolvedValue(report({ tables_written: 9, columns_written: 40 }));
    render(<OriginSystemPanel datasource={datasource()} projectId={1} />);

    await userEvent.selectOptions(screen.getByLabelText("Origin system"), "3");
    await userEvent.click(screen.getByRole("button", { name: "Import documentation" }));

    await waitFor(() =>
      expect(assignMutation.mutateAsync).toHaveBeenCalledWith({ datasourceId: 5, originSystemId: 3 })
    );
    expect(await screen.findByText(/Imported into 9 tables and 40 columns/)).toBeInTheDocument();
    // The promise made to the user about their own descriptions.
    expect(screen.getByText(/your own descriptions are untouched/)).toBeInTheDocument();
  });

  it("offers a re-import only when the reference has moved on", () => {
    const { rerender } = render(
      <OriginSystemPanel
        datasource={datasource({
          origin_system: 3,
          origin_system_name: "SAP Business One",
          origin_system_version: 4,
          origin_system_current_version: 4,
        })}
        projectId={1}
      />
    );
    expect(screen.queryByRole("button", { name: "Re-import" })).not.toBeInTheDocument();

    rerender(
      <OriginSystemPanel
        datasource={datasource({
          origin_system: 3,
          origin_system_name: "SAP Business One",
          origin_system_version: 4,
          origin_system_current_version: 6,
        })}
        projectId={1}
      />
    );
    expect(screen.getByRole("button", { name: "Re-import" })).toBeInTheDocument();
    expect(screen.getByText(/the reference is now v6/)).toBeInTheDocument();
  });

  it("lets an assigned system be removed", async () => {
    render(
      <OriginSystemPanel
        datasource={datasource({ origin_system: 3, origin_system_name: "SAP B1", origin_system_version: 1, origin_system_current_version: 1 })}
        projectId={1}
      />
    );

    await userEvent.click(screen.getByRole("button", { name: "Remove" }));

    await waitFor(() => expect(unassignMutation.mutateAsync).toHaveBeenCalledWith(5));
  });
});
