import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { NewQueryDialog } from "./new-query-dialog";

const mockUseDatasources = vi.fn();
const mockCreateQueryExec = { mutateAsync: vi.fn(), isPending: false };

vi.mock("@/hooks/useCatalog", () => ({
  useDatasources: (...args: unknown[]) => mockUseDatasources(...args),
}));

vi.mock("@/hooks/useSqldev", () => ({
  useCreateQueryExec: () => mockCreateQueryExec,
}));

describe("NewQueryDialog", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockUseDatasources.mockReturnValue({ data: [{ id: 1, name: "Sales DB", db_type: { name: "PostgreSQL" } }] });
    mockCreateQueryExec.mutateAsync = vi.fn();
  });

  it("pre-fills the prompt field with a default, editable value", () => {
    render(<NewQueryDialog projectId={1} open onOpenChange={vi.fn()} onCreated={vi.fn()} />);
    const textarea = screen.getByRole("textbox") as HTMLTextAreaElement;
    expect(textarea.value).toBe("Develop the Query");

    fireEvent.change(textarea, { target: { value: "Get top 10 customers by revenue" } });
    expect(textarea.value).toBe("Get top 10 customers by revenue");
  });

  it("submits the default prompt unmodified when the user just clicks Create", async () => {
    mockCreateQueryExec.mutateAsync.mockResolvedValue({ id: 42 });
    const onCreated = vi.fn();
    render(<NewQueryDialog projectId={1} open onOpenChange={vi.fn()} onCreated={onCreated} />);

    fireEvent.change(screen.getByRole("combobox"), { target: { value: "1" } });
    fireEvent.click(screen.getByRole("button", { name: "Create" }));

    await waitFor(() =>
      expect(mockCreateQueryExec.mutateAsync).toHaveBeenCalledWith(
        expect.objectContaining({ datasource: 1, prompt: "Develop the Query" })
      )
    );
    expect(onCreated).toHaveBeenCalledWith(42);
  });

  it("selects the datasource when the project has only one", async () => {
    mockCreateQueryExec.mutateAsync.mockResolvedValue({ id: 7 });
    render(<NewQueryDialog projectId={1} open onOpenChange={vi.fn()} onCreated={vi.fn()} />);
    expect((screen.getByRole("combobox") as HTMLSelectElement).value).toBe("1");

    fireEvent.click(screen.getByRole("button", { name: "Create" }));
    await waitFor(() =>
      expect(mockCreateQueryExec.mutateAsync).toHaveBeenCalledWith(expect.objectContaining({ datasource: 1 }))
    );
  });

  it("leaves the choice to the user when there are several datasources", () => {
    mockUseDatasources.mockReturnValue({
      data: [
        { id: 1, name: "Sales DB", db_type: { name: "PostgreSQL" } },
        { id: 2, name: "HR DB", db_type: { name: "SQL Server" } },
      ],
    });
    render(<NewQueryDialog projectId={1} open onOpenChange={vi.fn()} onCreated={vi.fn()} />);
    expect((screen.getByRole("combobox") as HTMLSelectElement).value).toBe("");
    fireEvent.click(screen.getByRole("button", { name: "Create" }));
    expect(screen.getByText("Choose a datasource first.")).toBeTruthy();
  });

  it("asks only for a datasource and a prompt", () => {
    render(<NewQueryDialog projectId={1} open onOpenChange={vi.fn()} onCreated={vi.fn()} />);
    expect(screen.getAllByRole("combobox")).toHaveLength(1);
  });
});
