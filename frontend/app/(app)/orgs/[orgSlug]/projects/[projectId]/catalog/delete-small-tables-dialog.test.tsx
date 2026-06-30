import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { DeleteSmallTablesDialog } from "./delete-small-tables-dialog";

const mockUseSmallTablesCount = vi.fn();
const mockDeleteSmallTables = { mutateAsync: vi.fn(), isPending: false };

vi.mock("@/hooks/useCatalog", () => ({
  useSmallTablesCount: (...args: unknown[]) => mockUseSmallTablesCount(...args),
  useDeleteSmallTables: () => mockDeleteSmallTables,
}));

describe("DeleteSmallTablesDialog", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockUseSmallTablesCount.mockReturnValue({ data: { count: 0 }, isLoading: false });
  });

  it("renders nothing when closed", () => {
    render(
      <DeleteSmallTablesDialog open={false} onOpenChange={vi.fn()} datasourceId={1} onDeleted={vi.fn()} />
    );
    expect(screen.queryByText("Delete tables with few rows")).not.toBeInTheDocument();
  });

  it("defaults the threshold to 0 and previews the matching count", () => {
    mockUseSmallTablesCount.mockReturnValue({ data: { count: 5 }, isLoading: false });
    render(
      <DeleteSmallTablesDialog open={true} onOpenChange={vi.fn()} datasourceId={1} onDeleted={vi.fn()} />
    );

    expect(mockUseSmallTablesCount).toHaveBeenCalledWith(1, 0, { enabled: true });
    expect(screen.getByText(/This will permanently delete 5 tables/)).toBeInTheDocument();
  });

  it("re-queries the preview count when the threshold changes", () => {
    render(
      <DeleteSmallTablesDialog open={true} onOpenChange={vi.fn()} datasourceId={1} onDeleted={vi.fn()} />
    );

    fireEvent.change(screen.getByRole("spinbutton"), { target: { value: "10" } });

    expect(mockUseSmallTablesCount).toHaveBeenLastCalledWith(1, 10, { enabled: true });
  });

  it("disables Delete and shows a validation message for a negative or non-numeric threshold", () => {
    render(
      <DeleteSmallTablesDialog open={true} onOpenChange={vi.fn()} datasourceId={1} onDeleted={vi.fn()} />
    );

    fireEvent.change(screen.getByRole("spinbutton"), { target: { value: "-1" } });

    expect(screen.getByText("Enter a whole number, 0 or more.")).toBeInTheDocument();
    expect(mockUseSmallTablesCount).toHaveBeenLastCalledWith(1, -1, { enabled: false });
  });

  it("disables Delete while the count is 0", () => {
    mockUseSmallTablesCount.mockReturnValue({ data: { count: 0 }, isLoading: false });
    render(
      <DeleteSmallTablesDialog open={true} onOpenChange={vi.fn()} datasourceId={1} onDeleted={vi.fn()} />
    );

    expect(screen.getByRole("button", { name: "Delete 0 tables" })).toBeDisabled();
  });

  it("deletes with the current threshold, reports the count, and closes", async () => {
    mockUseSmallTablesCount.mockReturnValue({ data: { count: 7 }, isLoading: false });
    mockDeleteSmallTables.mutateAsync = vi.fn().mockResolvedValue({ count: 7 });
    const onOpenChange = vi.fn();
    const onDeleted = vi.fn();
    render(
      <DeleteSmallTablesDialog open={true} onOpenChange={onOpenChange} datasourceId={1} onDeleted={onDeleted} />
    );

    fireEvent.change(screen.getByRole("spinbutton"), { target: { value: "3" } });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Delete 7 tables" }));
    });

    expect(mockDeleteSmallTables.mutateAsync).toHaveBeenCalledWith(3);
    expect(onDeleted).toHaveBeenCalledWith(7);
    expect(onOpenChange).toHaveBeenCalledWith(false);
  });

  it("surfaces an error and keeps the dialog open if delete fails", async () => {
    mockUseSmallTablesCount.mockReturnValue({ data: { count: 2 }, isLoading: false });
    mockDeleteSmallTables.mutateAsync = vi.fn().mockRejectedValue(new Error("boom"));
    const onOpenChange = vi.fn();
    render(
      <DeleteSmallTablesDialog open={true} onOpenChange={onOpenChange} datasourceId={1} onDeleted={vi.fn()} />
    );

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Delete 2 tables" }));
    });

    expect(screen.getByRole("alert")).toHaveTextContent("boom");
    expect(onOpenChange).not.toHaveBeenCalled();
  });

  it("cancel closes the dialog without deleting", () => {
    const onOpenChange = vi.fn();
    render(
      <DeleteSmallTablesDialog open={true} onOpenChange={onOpenChange} datasourceId={1} onDeleted={vi.fn()} />
    );

    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));

    expect(onOpenChange).toHaveBeenCalledWith(false);
    expect(mockDeleteSmallTables.mutateAsync).not.toHaveBeenCalled();
  });
});
