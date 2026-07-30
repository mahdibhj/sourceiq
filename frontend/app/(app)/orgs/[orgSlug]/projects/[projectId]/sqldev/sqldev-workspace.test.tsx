import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { useAppChromeStore } from "@/stores/app-chrome";
import { useSqldevTabsStore } from "@/stores/sqldev-tabs";
import { SqldevWorkspace } from "./sqldev-workspace";

// SQL Studio is full-viewport and only edits an already-open worksheet
// (SQL_DEV.md §15): these cover the workspace's half of that — the mode gate,
// the fixed-overlay classes, the project sidebar being hidden while Studio is
// on and always restored when it isn't, and tabs surviving a refresh.

vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(),
}));

const mockUseQueryExecs = vi.fn();

vi.mock("@/hooks/useSqldev", () => ({
  useQueryExec: () => ({ data: null, isLoading: false }),
  useQueryExecs: (...args: unknown[]) => mockUseQueryExecs(...args),
}));

// Panes that fetch on mount and aren't what's under test here.
vi.mock("./sqldev-tree", () => ({ SqldevTree: () => <div>tree</div> }));
vi.mock("./query-exec-chat-pane", () => ({ QueryExecChatPane: () => <div>chat</div> }));
vi.mock("./studio-object-tree", () => ({ StudioObjectTree: () => <div>object tree</div> }));
vi.mock("./query-exec-tabs", () => ({ QueryExecTabs: () => <div>tabs</div> }));
vi.mock("./query-exec-worksheet", () => ({ QueryExecWorksheet: () => <div>worksheet</div> }));
vi.mock("./context-rail", () => ({ ContextRail: () => <div>context rail</div> }));

function studioToggle() {
  return screen.getByRole("button", { name: /SQL Studio/ });
}

function openWorksheet(id: number) {
  act(() => {
    useSqldevTabsStore.setState({ openIds: [id], activeId: id });
  });
}

describe("SqldevWorkspace", () => {
  beforeEach(() => {
    localStorage.clear();
    mockUseQueryExecs.mockReturnValue({ data: [] });
    useAppChromeStore.setState({ sidebarHidden: false });
    useSqldevTabsStore.setState({ projectId: null, restoredFor: null, openIds: [], activeId: null });
  });

  describe("SQL Studio mode gate", () => {
    it("disables the toggle while no worksheet is open", () => {
      render(<SqldevWorkspace projectId={1} />);

      expect(studioToggle()).toBeDisabled();
      expect(studioToggle()).toHaveAttribute("title", expect.stringContaining("Open a query first"));
    });

    it("enables the toggle once a worksheet is open", () => {
      render(<SqldevWorkspace projectId={1} />);

      openWorksheet(4);

      expect(studioToggle()).toBeEnabled();
    });

    it("drops back to Normal mode when the last worksheet is closed from Studio", async () => {
      render(<SqldevWorkspace projectId={1} />);
      openWorksheet(4);
      await userEvent.click(studioToggle());
      expect(useAppChromeStore.getState().sidebarHidden).toBe(true);

      act(() => {
        useSqldevTabsStore.setState({ openIds: [], activeId: null });
      });

      await waitFor(() => expect(useAppChromeStore.getState().sidebarHidden).toBe(false));
      expect(studioToggle()).toBeDisabled();
    });
  });

  describe("the context rail", () => {
    const contextToggle = () => screen.getByRole("button", { name: /Context/ });

    it("is disabled with no worksheet open, since there'd be nothing in it", () => {
      render(<SqldevWorkspace projectId={1} />);
      expect(contextToggle()).toBeDisabled();
      expect(screen.queryByText("context rail")).not.toBeInTheDocument();
    });

    it("shows beside an open worksheet and toggles off", async () => {
      render(<SqldevWorkspace projectId={1} />);
      openWorksheet(4);
      expect(screen.getByText("context rail")).toBeInTheDocument();

      await userEvent.click(contextToggle());
      expect(screen.queryByText("context rail")).not.toBeInTheDocument();
    });

    it("stays available in Studio mode — that's where SQL is written by hand", async () => {
      render(<SqldevWorkspace projectId={1} />);
      openWorksheet(4);

      await userEvent.click(studioToggle());

      expect(screen.getByText("context rail")).toBeInTheDocument();
      expect(contextToggle()).toBeEnabled();
    });

    it("keeps one open/closed state across a mode switch, not two", async () => {
      render(<SqldevWorkspace projectId={1} />);
      openWorksheet(4);

      await userEvent.click(contextToggle()); // hide it in Normal
      await userEvent.click(studioToggle());

      // Entering Studio must not resurrect a rail the user just dismissed.
      expect(screen.queryByText("context rail")).not.toBeInTheDocument();
    });
  });

  describe("full screen", () => {
    it("starts in Normal mode with the sidebar showing", () => {
      render(<SqldevWorkspace projectId={1} />);

      expect(useAppChromeStore.getState().sidebarHidden).toBe(false);
    });

    it("hides the project sidebar and goes fixed-viewport in Studio mode", async () => {
      const { container } = render(<SqldevWorkspace projectId={1} />);
      openWorksheet(4);

      await userEvent.click(studioToggle());

      expect(useAppChromeStore.getState().sidebarHidden).toBe(true);
      expect(container.firstElementChild?.className).toContain("fixed inset-0");
    });

    it("restores the sidebar when Studio mode is toggled back off", async () => {
      render(<SqldevWorkspace projectId={1} />);
      openWorksheet(4);

      await userEvent.click(studioToggle());
      await userEvent.click(studioToggle());

      expect(useAppChromeStore.getState().sidebarHidden).toBe(false);
    });

    it("restores the sidebar when the workspace unmounts while still in Studio mode", async () => {
      // The stranding case: navigating away from SQL Dev without leaving Studio
      // first must not leave the whole app without navigation.
      const { unmount } = render(<SqldevWorkspace projectId={1} />);
      openWorksheet(4);
      await userEvent.click(studioToggle());

      unmount();

      expect(useAppChromeStore.getState().sidebarHidden).toBe(false);
    });
  });

  describe("remembering open worksheets across a refresh", () => {
    it("re-opens the saved tabs once the live worksheet list is in", async () => {
      localStorage.setItem("sqldev-open-tabs-1", JSON.stringify({ openIds: [4, 9], activeId: 9 }));
      mockUseQueryExecs.mockReturnValue({ data: [{ id: 4 }, { id: 9 }] });

      render(<SqldevWorkspace projectId={1} />);

      await waitFor(() => expect(useSqldevTabsStore.getState().activeId).toBe(9));
      expect(useSqldevTabsStore.getState().openIds).toEqual([4, 9]);
    });

    it("drops saved tabs whose worksheet no longer exists", async () => {
      localStorage.setItem("sqldev-open-tabs-1", JSON.stringify({ openIds: [4, 99], activeId: 99 }));
      mockUseQueryExecs.mockReturnValue({ data: [{ id: 4 }] });

      render(<SqldevWorkspace projectId={1} />);

      await waitFor(() => expect(useSqldevTabsStore.getState().openIds).toEqual([4]));
      // The saved active tab is gone, so the first surviving one takes over
      // rather than leaving the workspace with tabs but nothing selected.
      expect(useSqldevTabsStore.getState().activeId).toBe(4);
    });

    it("ignores tabs saved for a different project", async () => {
      localStorage.setItem("sqldev-open-tabs-2", JSON.stringify({ openIds: [7], activeId: 7 }));
      mockUseQueryExecs.mockReturnValue({ data: [{ id: 7 }] });

      render(<SqldevWorkspace projectId={1} />);

      await waitFor(() => expect(useSqldevTabsStore.getState().restoredFor).toBe(1));
      expect(useSqldevTabsStore.getState().openIds).toEqual([]);
    });
  });
});
