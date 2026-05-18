import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { Drawer } from "./drawer";

describe("Drawer", () => {
  beforeEach(() => {
    localStorage.clear();
    Object.defineProperty(window, "innerWidth", { writable: true, configurable: true, value: 1200 });
  });

  afterEach(() => {
    localStorage.clear();
  });

  function getPanel() {
    return screen.getByRole("separator", { name: "Resize panel" }).parentElement as HTMLElement;
  }

  it("renders at the default width", () => {
    render(
      <Drawer open onOpenChange={() => {}} title="Test">
        content
      </Drawer>
    );
    expect(getPanel().style.width).toBe("448px");
  });

  it("dragging the resize handle changes the panel width", () => {
    render(
      <Drawer open onOpenChange={() => {}} title="Test">
        content
      </Drawer>
    );

    fireEvent.mouseDown(screen.getByRole("separator", { name: "Resize panel" }));
    fireEvent(window, new MouseEvent("mousemove", { clientX: 700, bubbles: true }));

    expect(getPanel().style.width).toBe("500px"); // innerWidth(1200) - clientX(700)
  });

  it("clamps the width to a sane minimum", () => {
    render(
      <Drawer open onOpenChange={() => {}} title="Test">
        content
      </Drawer>
    );

    fireEvent.mouseDown(screen.getByRole("separator", { name: "Resize panel" }));
    fireEvent(window, new MouseEvent("mousemove", { clientX: 1190, bubbles: true }));

    expect(getPanel().style.width).toBe("320px");
  });

  it("persists the width after the drag ends and restores it on the next mount", () => {
    const { unmount } = render(
      <Drawer open onOpenChange={() => {}} title="Test">
        content
      </Drawer>
    );
    fireEvent.mouseDown(screen.getByRole("separator", { name: "Resize panel" }));
    fireEvent(window, new MouseEvent("mousemove", { clientX: 700, bubbles: true }));
    fireEvent(window, new MouseEvent("mouseup", { bubbles: true }));
    unmount();

    render(
      <Drawer open onOpenChange={() => {}} title="Test">
        content
      </Drawer>
    );
    expect(getPanel().style.width).toBe("500px");
  });
});
