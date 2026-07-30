import { beforeEach, describe, expect, it } from "vitest";
import { useSqldevTabsStore } from "./sqldev-tabs";

const initial = { projectId: null, restoredFor: null, openIds: [], activeId: null };

function state() {
  return useSqldevTabsStore.getState();
}

describe("useSqldevTabsStore", () => {
  beforeEach(() => {
    localStorage.clear();
    useSqldevTabsStore.setState(initial);
  });

  it("persists open tabs under a per-project key", () => {
    state().setProject(3);
    state().openQueryExec(11);
    state().openQueryExec(12);

    expect(JSON.parse(localStorage.getItem("sqldev-open-tabs-3") as string)).toEqual({
      openIds: [11, 12],
      activeId: 12,
    });
  });

  it("keeps the persisted copy in step with closing a tab and switching tabs", () => {
    state().setProject(3);
    state().openQueryExec(11);
    state().openQueryExec(12);

    state().closeTab(12);
    expect(JSON.parse(localStorage.getItem("sqldev-open-tabs-3") as string)).toEqual({ openIds: [11], activeId: 11 });

    state().openQueryExec(12);
    state().setActiveId(11);
    expect(JSON.parse(localStorage.getItem("sqldev-open-tabs-3") as string)).toEqual({
      openIds: [11, 12],
      activeId: 11,
    });
  });

  it("clears the open tabs when the project changes", () => {
    state().setProject(3);
    state().openQueryExec(11);

    state().setProject(4);

    expect(state().openIds).toEqual([]);
    expect(state().activeId).toBeNull();
    // Project 3's tabs are still on disk — going back to it restores them.
    expect(localStorage.getItem("sqldev-open-tabs-3")).not.toBeNull();
  });

  it("restores only ids that still exist, and re-persists the pruned list", () => {
    localStorage.setItem("sqldev-open-tabs-3", JSON.stringify({ openIds: [11, 12, 13], activeId: 13 }));
    state().setProject(3);

    state().restoreSaved(3, [11, 13]);

    expect(state().openIds).toEqual([11, 13]);
    expect(state().activeId).toBe(13);
    expect(JSON.parse(localStorage.getItem("sqldev-open-tabs-3") as string)).toEqual({
      openIds: [11, 13],
      activeId: 13,
    });
  });

  it("only restores once, so tabs the user closed don't come back", () => {
    localStorage.setItem("sqldev-open-tabs-3", JSON.stringify({ openIds: [11], activeId: 11 }));
    state().setProject(3);
    state().restoreSaved(3, [11]);

    state().closeTab(11);
    state().restoreSaved(3, [11]);

    expect(state().openIds).toEqual([]);
  });

  it("does not clobber a worksheet the user opened before the list arrived", () => {
    localStorage.setItem("sqldev-open-tabs-3", JSON.stringify({ openIds: [11], activeId: 11 }));
    state().setProject(3);
    state().openQueryExec(12); // e.g. the ?openQueryExec= deep link

    state().restoreSaved(3, [11, 12]);

    expect(state().openIds).toEqual([12]);
    expect(state().activeId).toBe(12);
  });

  it("survives unparseable saved state", () => {
    localStorage.setItem("sqldev-open-tabs-3", "{not json");
    state().setProject(3);

    expect(() => state().restoreSaved(3, [11])).not.toThrow();
    expect(state().openIds).toEqual([]);
  });
});
