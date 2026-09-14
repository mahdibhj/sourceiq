import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { DataSource } from "@/types/datasource";
import type { ProjectRelation } from "@/types/relationships";
import { RelationshipsExplorer } from "./relationships-explorer";

const mockUseDatasources = vi.fn();
const mockUseProjectRelations = vi.fn();
const mockSetValidated = { mutateAsync: vi.fn(), isPending: false };

vi.mock("@/hooks/useCatalog", () => ({
  useDatasources: (...args: unknown[]) => mockUseDatasources(...args),
}));

vi.mock("@/hooks/useRelationships", () => ({
  useProjectRelations: (...args: unknown[]) => mockUseProjectRelations(...args),
  useSetRelationValidated: () => mockSetValidated,
}));

function relation(overrides: Partial<ProjectRelation> = {}): ProjectRelation {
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
    confidence: 0.85,
    is_validated: false,
    relationship_role: "fact_to_dimension",
    created_at: "2026-01-01T00:00:00Z",
    from_datasource_id: 1,
    from_datasource_name: "ERP",
    to_datasource_id: 1,
    to_datasource_name: "ERP",
    ...overrides,
  };
}

function renderExplorer(canEdit = true) {
  return render(<RelationshipsExplorer orgSlug="acme" projectId={1} canEdit={canEdit} />);
}

describe("RelationshipsExplorer", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockSetValidated.mutateAsync = vi.fn().mockResolvedValue(relation({ is_validated: true }));
    mockUseDatasources.mockReturnValue({ data: [{ id: 1, name: "ERP" }, { id: 2, name: "CRM" }] as DataSource[] });
    mockUseProjectRelations.mockReturnValue({
      data: [
        relation(),
        relation({
          id: 2,
          // DRF serialises the DecimalField as a string — must still read as a percentage.
          confidence: "0.500" as unknown as number,
          source: "manual",
          is_validated: true,
          relationship_role: "lookup",
        }),
      ],
      isLoading: false,
      error: null,
    });
  });

  it("lists relations with type, role, confidence, source and review state", () => {
    renderExplorer();
    expect(screen.getByRole("heading", { name: "Relationships" })).toBeInTheDocument();
    expect(screen.getByText("85%")).toBeInTheDocument();
    expect(screen.getByText("50%")).toBeInTheDocument();
    expect(screen.getByText("Fact to dimension")).toBeInTheDocument();
    expect(screen.getByText("Lookup")).toBeInTheDocument();
    expect(screen.getAllByText("Many to one")).toHaveLength(2);
    const [, firstRow, secondRow] = screen.getAllByRole("row");
    expect(within(firstRow).getByText("To review")).toBeInTheDocument();
    expect(within(secondRow).getByText("Validated")).toBeInTheDocument();
    expect(screen.getByText(/1 of 2 validated/)).toBeInTheDocument();
  });

  it("links both ends' tables to the Schema Explorer deep link", () => {
    renderExplorer();
    expect(screen.getAllByRole("link", { name: "public.orders" })[0]).toHaveAttribute(
      "href",
      "/orgs/acme/projects/1/catalog?openTable=100"
    );
    expect(screen.getAllByRole("link", { name: "public.customers" })[0]).toHaveAttribute(
      "href",
      "/orgs/acme/projects/1/catalog?openTable=200"
    );
  });

  it("passes the datasource, review and source filters to the query", () => {
    renderExplorer();
    expect(mockUseProjectRelations).toHaveBeenLastCalledWith(1, { datasourceId: null, review: "all", source: null });
    fireEvent.change(screen.getByLabelText("Data source"), { target: { value: "2" } });
    fireEvent.change(screen.getByLabelText("Review state"), { target: { value: "to_review" } });
    fireEvent.change(screen.getByLabelText("Source"), { target: { value: "imported" } });
    expect(mockUseProjectRelations).toHaveBeenLastCalledWith(1, { datasourceId: 2, review: "to_review", source: "imported" });
  });

  it("toggles validation for a user with catalog edit", async () => {
    renderExplorer(true);
    fireEvent.click(screen.getByRole("button", { name: /^Validate public\.orders\.customer_id/ }));
    await waitFor(() => expect(mockSetValidated.mutateAsync).toHaveBeenCalledWith({ relationId: 1, isValidated: true }));
    fireEvent.click(screen.getByRole("button", { name: /^Unvalidate/ }));
    await waitFor(() => expect(mockSetValidated.mutateAsync).toHaveBeenCalledWith({ relationId: 2, isValidated: false }));
  });

  it("shows the mutation error", async () => {
    mockSetValidated.mutateAsync = vi.fn().mockRejectedValue(new Error("Forbidden"));
    renderExplorer(true);
    fireEvent.click(screen.getByRole("button", { name: /^Validate public\.orders/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Forbidden");
  });

  it("has no validate toggle without catalog edit — absent, not disabled", () => {
    renderExplorer(false);
    expect(screen.queryByRole("button", { name: /^(Validate|Unvalidate) / })).not.toBeInTheDocument();
    expect(screen.queryByRole("columnheader", { name: "Review" })).not.toBeInTheDocument();
  });

  it("tells filters apart from an empty project", () => {
    mockUseProjectRelations.mockReturnValue({ data: [], isLoading: false, error: null });
    renderExplorer();
    expect(screen.getByText(/No relationship detected or declared yet/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Source"), { target: { value: "manual" } });
    expect(screen.getByText("No relationship matches these filters.")).toBeInTheDocument();
  });
});
