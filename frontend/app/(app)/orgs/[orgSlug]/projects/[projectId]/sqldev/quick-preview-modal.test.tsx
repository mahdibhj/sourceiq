import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { QuickPreviewModal } from "./quick-preview-modal";

describe("QuickPreviewModal", () => {
  it("shows a loading state while running", () => {
    render(<QuickPreviewModal tableLabel="public.orders" sample={null} loading error={null} onClose={vi.fn()} />);
    expect(screen.getByText("Running…")).toBeInTheDocument();
  });

  it("shows the error message instead of a grid when the preview fails", () => {
    render(
      <QuickPreviewModal
        tableLabel="public.orders"
        sample={null}
        loading={false}
        error="connection refused"
        onClose={vi.fn()}
      />
    );
    expect(screen.getByText("connection refused")).toBeInTheDocument();
  });

  it("renders the result grid once the sample arrives", () => {
    render(
      <QuickPreviewModal
        tableLabel="public.orders"
        sample={{ columns: ["id"], rows: [[1], [2]], row_count: 2, truncated: false }}
        loading={false}
        error={null}
        onClose={vi.fn()}
      />
    );
    expect(screen.getByText("Top 100 rows — public.orders")).toBeInTheDocument();
    expect(screen.getByText("id")).toBeInTheDocument();
    expect(screen.getByText("2 rows")).toBeInTheDocument();
  });

  it("closes via the X button", () => {
    const onClose = vi.fn();
    render(<QuickPreviewModal tableLabel="public.orders" sample={null} loading error={null} onClose={onClose} />);
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(onClose).toHaveBeenCalled();
  });

  it("closes on a backdrop click but not on a click inside the card", () => {
    const onClose = vi.fn();
    render(<QuickPreviewModal tableLabel="public.orders" sample={null} loading error={null} onClose={onClose} />);
    fireEvent.click(screen.getByText("Running…"));
    expect(onClose).not.toHaveBeenCalled();

    // Portaled to document.body (same as components/ui/drawer.tsx), not the RTL render container.
    const backdrop = document.body.querySelector(".bg-black\\/30");
    expect(backdrop).not.toBeNull();
    fireEvent.click(backdrop as Element);
    expect(onClose).toHaveBeenCalled();
  });

  it("closes on Escape", () => {
    const onClose = vi.fn();
    render(<QuickPreviewModal tableLabel="public.orders" sample={null} loading error={null} onClose={onClose} />);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).toHaveBeenCalled();
  });
});
