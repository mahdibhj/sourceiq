import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { DsColumn, TableRelation } from "@/types/catalog";
import { RelationsPanel } from "./relations-panel";

const mockUseRelations = vi.fn();
const mockUpdateRelation = { mutate: vi.fn() };
const mockValidateAll = { mutateAsync: vi.fn(), isPending: false };
const mockImportRelations = { mutateAsync: vi.fn(), isPending: false };
const mockUseTables = vi.fn();
const mockUseTable = vi.fn();
const mockCreateRelation = { mutateAsync: vi.fn(), isPending: false };

vi.mock("@/hooks/useCatalog", () => ({
  useRelations: (...args: unknown[]) => mockUseRelations(...args),
  useUpdateRelation: () => mockUpdateRelation,
  useValidateAllRelations: () => mockValidateAll,
  useImportRelations: () => mockImportRelations,
  useTables: (...args: unknown[]) => mockUseTables(...args),
  useTable: (...args: unknown[]) => mockUseTable(...args),
  useCreateRelation: () => mockCreateRelation,
}));

function relation(overrides: Partial<TableRelation> = {}): TableRelation {
  return {
    id: 1,
    from_column: 10,
    from_column_name: "customer_id",
    from_table_name: "public.orders",
    from_table_id: 100,
    to_column: 20,
    to_column_name: "id",
    to_table_name: "public.customers",
    to_table_id: 200,
    relation_type: "many_to_one",
    source: "generated",
    confidence: 0.9,
    is_validated: false,
    relationship_role: "fact_to_dimension",
    created_at: "2026-01-01T00:00:00Z",
    ...overrides,
  };
}

const columns: DsColumn[] = [
  {
    id: 10,
    ds_table: 1,
    name: "customer_id",
    data_type: "integer",
    ordinal_position: 1,
    is_nullable: false,
    is_primary_key: false,
    description: "",
    description_source: "",
    ai_description: "",
    profiling_stats: null,
    null_percentage: null,
    distinct_percentage: null,
    value_domain: null,
  },
];

describe("RelationsPanel", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockValidateAll.mutateAsync = vi.fn();
    mockValidateAll.isPending = false;
    mockImportRelations.mutateAsync = vi.fn();
    mockImportRelations.isPending = false;
    mockUseTables.mockReturnValue({ data: [] });
    mockUseTable.mockReturnValue({ data: undefined });
    mockCreateRelation.mutateAsync = vi.fn();
    mockCreateRelation.isPending = false;
  });

  it("shows a loading state", () => {
    mockUseRelations.mockReturnValue({ data: undefined, isLoading: true, error: null });
    render(<RelationsPanel tableId={1} datasourceId={2} columns={columns} />);
    expect(screen.getByText("Loading…")).toBeInTheDocument();
  });

  it("shows an error state", () => {
    mockUseRelations.mockReturnValue({ data: undefined, isLoading: false, error: new Error("boom") });
    render(<RelationsPanel tableId={1} datasourceId={2} columns={columns} />);
    expect(screen.getByText("boom")).toBeInTheDocument();
  });

  it("shows an empty state and disables validate-all when there are no relations", () => {
    mockUseRelations.mockReturnValue({ data: [], isLoading: false, error: null });
    render(<RelationsPanel tableId={1} datasourceId={2} columns={columns} />);
    expect(screen.getByText("No relations detected or defined yet.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Validate all relationships" })).toBeDisabled();
  });

  it("disables validate-all once every relation is already validated", () => {
    mockUseRelations.mockReturnValue({
      data: [relation({ is_validated: true }), relation({ id: 2, is_validated: true })],
      isLoading: false,
      error: null,
    });
    render(<RelationsPanel tableId={1} datasourceId={2} columns={columns} />);
    expect(screen.getByRole("button", { name: "Validate all relationships" })).toBeDisabled();
  });

  it("enables validate-all when at least one relation is unvalidated, and shows the success message", async () => {
    mockUseRelations.mockReturnValue({
      data: [relation({ is_validated: false }), relation({ id: 2, is_validated: true })],
      isLoading: false,
      error: null,
    });
    mockValidateAll.mutateAsync.mockResolvedValue({ updated: 1 });

    render(<RelationsPanel tableId={1} datasourceId={2} columns={columns} />);
    const button = screen.getByRole("button", { name: "Validate all relationships" });
    expect(button).toBeEnabled();

    fireEvent.click(button);

    await waitFor(() => expect(screen.getByText("Validated 1 relationship.")).toBeInTheDocument());
    expect(mockValidateAll.mutateAsync).toHaveBeenCalledTimes(1);
  });

  it("shows an error message when validate-all fails", async () => {
    mockUseRelations.mockReturnValue({
      data: [relation({ is_validated: false })],
      isLoading: false,
      error: null,
    });
    mockValidateAll.mutateAsync.mockRejectedValue(new Error("validation failed"));

    render(<RelationsPanel tableId={1} datasourceId={2} columns={columns} />);
    fireEvent.click(screen.getByRole("button", { name: "Validate all relationships" }));

    await waitFor(() => expect(screen.getByText("validation failed")).toBeInTheDocument());
  });

  it("renders each relation row, its confidence, and updates the role on change", () => {
    mockUseRelations.mockReturnValue({
      data: [
        relation(),
        relation({ id: 2, from_column_name: "region_id", to_column_name: "region_code", confidence: null }),
      ],
      isLoading: false,
      error: null,
    });
    render(<RelationsPanel tableId={1} datasourceId={2} columns={columns} />);

    expect(screen.getByText("customer_id")).toBeInTheDocument();
    expect(screen.getByText("id")).toBeInTheDocument();
    expect(screen.getByText("90%")).toBeInTheDocument();
    expect(screen.getByText("—")).toBeInTheDocument();

    fireEvent.change(screen.getAllByRole("combobox")[0], { target: { value: "lookup" } });
    expect(mockUpdateRelation.mutate).toHaveBeenCalledWith({
      relationId: 1,
      input: { relationship_role: "lookup" },
    });
  });

  it("toggles the validated checkbox", () => {
    mockUseRelations.mockReturnValue({ data: [relation({ is_validated: false })], isLoading: false, error: null });
    render(<RelationsPanel tableId={1} datasourceId={2} columns={columns} />);

    fireEvent.click(screen.getByRole("checkbox"));
    expect(mockUpdateRelation.mutate).toHaveBeenCalledWith({
      relationId: 1,
      input: { is_validated: true },
    });
  });

  it("opens the import dialog", () => {
    mockUseRelations.mockReturnValue({ data: [], isLoading: false, error: null });
    render(<RelationsPanel tableId={1} datasourceId={2} columns={columns} />);

    expect(screen.queryByText("Import relations from CSV")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Import relations (CSV)" }));
    expect(screen.getByText("Import relations from CSV")).toBeInTheDocument();
  });

  describe("Add relation dialog", () => {
    it("opens on demand, listing this table's own columns as from-column options", () => {
      mockUseRelations.mockReturnValue({ data: [], isLoading: false, error: null });
      render(<RelationsPanel tableId={1} datasourceId={2} columns={columns} />);

      expect(screen.queryByText("From column (this table)")).not.toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: "Add relation" }));

      expect(screen.getByText("From column (this table)")).toBeInTheDocument();
      expect(screen.getByRole("option", { name: "customer_id" })).toBeInTheDocument();
    });

    it("cascades to-table -> to-column and creates the relation", async () => {
      mockUseRelations.mockReturnValue({ data: [], isLoading: false, error: null });
      mockUseTables.mockReturnValue({
        data: [{ id: 200, schema_name: "public", table_name: "customers" }],
      });
      mockUseTable.mockReturnValue({
        data: { id: 200, columns: [{ id: 99, name: "id" }] },
      });
      mockCreateRelation.mutateAsync.mockResolvedValue({});

      render(<RelationsPanel tableId={1} datasourceId={2} columns={columns} />);
      fireEvent.click(screen.getByRole("button", { name: "Add relation" }));

      // re-queried after each change: the "to column" select only mounts once a
      // to-table is picked, shifting later selects' indices in the DOM.
      fireEvent.change(screen.getAllByRole("combobox")[0], { target: { value: "10" } }); // from column
      fireEvent.change(screen.getAllByRole("combobox")[1], { target: { value: "200" } }); // to table
      fireEvent.change(screen.getAllByRole("combobox")[2], { target: { value: "99" } }); // to column

      const addRelationButtons = screen.getAllByRole("button", { name: "Add relation" });
      fireEvent.click(addRelationButtons[addRelationButtons.length - 1]);

      await waitFor(() =>
        expect(mockCreateRelation.mutateAsync).toHaveBeenCalledWith({
          from_column: 10,
          to_column: 99,
          relation_type: "many_to_one",
        })
      );
    });
  });
});
