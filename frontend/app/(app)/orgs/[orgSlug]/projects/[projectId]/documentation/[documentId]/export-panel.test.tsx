import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { DocExportItem } from "@/types/documentation";
import { ExportPanel } from "./export-panel";

const mockUseExports = vi.fn();
const mockRequest = { mutateAsync: vi.fn(), isPending: false };
const mockDownloadExport = vi.fn();

vi.mock("@/hooks/useDocumentation", () => ({
  useExports: (...args: unknown[]) => mockUseExports(...args),
  useRequestExport: () => mockRequest,
}));

vi.mock("@/lib/actions/documentation", () => ({
  downloadExport: (...args: unknown[]) => mockDownloadExport(...args),
}));

function exportItem(overrides: Partial<DocExportItem> = {}): DocExportItem {
  return {
    id: 1,
    snapshot: 1,
    format: "pdf",
    status: "pending",
    file_size: null,
    error_message: "",
    created_at: "2026-01-01T00:00:00Z",
    completed_at: null,
    ...overrides,
  };
}

/** The click that actually saves the file — asserted instead of a real download,
 * which jsdom won't perform. */
function anchorClicks() {
  return clickSpy.mock.instances as unknown as HTMLAnchorElement[];
}

let clickSpy: ReturnType<typeof vi.spyOn>;

describe("ExportPanel", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockRequest.isPending = false;
    mockUseExports.mockReturnValue({ data: [] });
    mockDownloadExport.mockResolvedValue({ ok: true, data: { base64: "", contentType: "application/pdf" } });
    clickSpy = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    URL.createObjectURL = vi.fn(() => "blob:fake");
    URL.revokeObjectURL = vi.fn();
  });

  it("offers exactly PDF and Word once opened", async () => {
    render(<ExportPanel documentId={1} title="Doc" />);

    expect(screen.queryByRole("button", { name: "PDF" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Export ▾" }));

    expect(screen.getByRole("button", { name: "PDF" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Word" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "HTML" })).not.toBeInTheDocument();
  });

  it("keeps the Export button on one line", () => {
    render(<ExportPanel documentId={1} title="Doc" />);

    expect(screen.getByRole("button", { name: "Export ▾" }).className).toContain("whitespace-nowrap");
  });

  it("requests the chosen format and downloads it by itself once it is ready", async () => {
    mockRequest.mutateAsync.mockResolvedValue(exportItem({ id: 7, format: "docx" }));
    const { rerender } = render(<ExportPanel documentId={1} title="Client doc" />);

    await userEvent.click(screen.getByRole("button", { name: "Export ▾" }));
    await userEvent.click(screen.getByRole("button", { name: "Word" }));

    expect(mockRequest.mutateAsync).toHaveBeenCalledWith("docx");
    // Still rendering — nothing downloaded yet, and the user is told to wait.
    mockUseExports.mockReturnValue({ data: [exportItem({ id: 7, format: "docx", status: "pending" })] });
    rerender(<ExportPanel documentId={1} title="Client doc" />);
    expect(await screen.findByText(/Preparing Word/)).toBeInTheDocument();
    expect(mockDownloadExport).not.toHaveBeenCalled();

    // The poll comes back ready: the download fires without a second click.
    mockUseExports.mockReturnValue({ data: [exportItem({ id: 7, format: "docx", status: "ready" })] });
    rerender(<ExportPanel documentId={1} title="Client doc" />);
    await waitFor(() => expect(mockDownloadExport).toHaveBeenCalledWith(7));
    await waitFor(() => expect(clickSpy).toHaveBeenCalled());
    expect(anchorClicks()[0].download).toBe("Client doc.docx");
  });

  it("downloads an export only once, even if the poll re-reports it as ready", async () => {
    mockRequest.mutateAsync.mockResolvedValue(exportItem({ id: 7 }));
    const { rerender } = render(<ExportPanel documentId={1} title="Doc" />);
    await userEvent.click(screen.getByRole("button", { name: "Export ▾" }));
    await userEvent.click(screen.getByRole("button", { name: "PDF" }));

    const ready = { data: [exportItem({ id: 7, status: "ready" })] };
    mockUseExports.mockReturnValue(ready);
    rerender(<ExportPanel documentId={1} title="Doc" />);
    await waitFor(() => expect(mockDownloadExport).toHaveBeenCalledTimes(1));

    // A later poll returns the same list; no second file lands in Downloads.
    mockUseExports.mockReturnValue({ ...ready });
    rerender(<ExportPanel documentId={1} title="Doc" />);
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(mockDownloadExport).toHaveBeenCalledTimes(1);
  });

  it("surfaces a failed render instead of waiting forever", async () => {
    mockRequest.mutateAsync.mockResolvedValue(exportItem({ id: 8 }));
    const { rerender } = render(<ExportPanel documentId={1} title="Doc" />);
    await userEvent.click(screen.getByRole("button", { name: "Export ▾" }));
    await userEvent.click(screen.getByRole("button", { name: "PDF" }));

    mockUseExports.mockReturnValue({
      data: [exportItem({ id: 8, status: "failed", error_message: "WeasyPrint is missing." })],
    });
    rerender(<ExportPanel documentId={1} title="Doc" />);

    expect(await screen.findByText("WeasyPrint is missing.")).toBeInTheDocument();
    expect(mockDownloadExport).not.toHaveBeenCalled();
  });

  it("shows no history of past exports — just the two format buttons", async () => {
    mockUseExports.mockReturnValue({
      data: [exportItem({ id: 3, format: "pdf", status: "ready" }), exportItem({ id: 4, format: "docx", status: "failed" })],
    });
    render(<ExportPanel documentId={1} title="Doc" />);

    await userEvent.click(screen.getByRole("button", { name: "Export ▾" }));

    expect(screen.queryByRole("button", { name: "Download" })).not.toBeInTheDocument();
    expect(screen.queryByText("No exports yet.")).not.toBeInTheDocument();
    expect(screen.queryByText("failed")).not.toBeInTheDocument();
    expect(screen.getAllByRole("button")).toHaveLength(3); // Export ▾, PDF, Word
  });
});
