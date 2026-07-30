import { create } from "zustand";

// Open worksheet tabs survive a refresh — same
// localStorage-on-write convention as the SQL Dev left-panel width and the
// sidebar collapse flag, but keyed per project: a `QueryExec` id only means
// anything inside its own project, so one key per project rather than one
// shared key that would need a mismatch branch.
const STORAGE_KEY_PREFIX = "sqldev-open-tabs-";

type Persisted = { openIds: number[]; activeId: number | null };

function storageKey(projectId: number): string {
  return `${STORAGE_KEY_PREFIX}${projectId}`;
}

function save(projectId: number | null, persisted: Persisted): void {
  if (projectId === null) return;
  localStorage.setItem(storageKey(projectId), JSON.stringify(persisted));
}

function read(projectId: number): Persisted | null {
  const raw = localStorage.getItem(storageKey(projectId));
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as Partial<Persisted>;
    if (!Array.isArray(parsed.openIds)) return null;
    const openIds = parsed.openIds.filter((id): id is number => typeof id === "number");
    const activeId = typeof parsed.activeId === "number" ? parsed.activeId : null;
    return { openIds, activeId };
  } catch {
    // Hand-edited or half-written localStorage shouldn't break the screen —
    // treat it as "nothing saved" and let the next write overwrite it.
    return null;
  }
}

type SqldevTabsState = {
  /** Which project the open tabs belong to — see `setProject`. */
  projectId: number | null;
  /** The project whose saved tabs have already been restored, so a re-render
   * (or a refetch of the worksheet list) never re-opens tabs the user closed. */
  restoredFor: number | null;
  openIds: number[];
  activeId: number | null;
  openQueryExec: (id: number) => void;
  closeTab: (id: number) => void;
  setActiveId: (id: number) => void;
  /** Called by the workspace on mount. Switching projects clears the tabs —
   * worksheet ids are project-scoped, so project A's tabs are meaningless (and
   * would 404) in project B. */
  setProject: (projectId: number) => void;
  /** Re-opens the tabs saved for this project, keeping only ids still present
   * in `validIds` (the live, non-archived worksheet list) — a deleted or
   * archived worksheet would otherwise restore as a tab that never loads. */
  restoreSaved: (projectId: number, validIds: number[]) => void;
};

export const useSqldevTabsStore = create<SqldevTabsState>((set, get) => ({
  projectId: null,
  restoredFor: null,
  openIds: [],
  activeId: null,
  openQueryExec: (id) => {
    const { openIds, projectId } = get();
    const next = { openIds: openIds.includes(id) ? openIds : [...openIds, id], activeId: id };
    save(projectId, next);
    set(next);
  },
  closeTab: (id) => {
    const { openIds, activeId, projectId } = get();
    const closedIndex = openIds.indexOf(id);
    const remaining = openIds.filter((openId) => openId !== id);
    let nextActive = activeId;
    if (activeId === id) {
      nextActive = remaining[closedIndex] ?? remaining[closedIndex - 1] ?? null;
    }
    const next = { openIds: remaining, activeId: nextActive };
    save(projectId, next);
    set(next);
  },
  setActiveId: (id) => {
    const { openIds, projectId } = get();
    save(projectId, { openIds, activeId: id });
    set({ activeId: id });
  },
  setProject: (projectId) => {
    if (get().projectId === projectId) return;
    set({ projectId, restoredFor: null, openIds: [], activeId: null });
  },
  restoreSaved: (projectId, validIds) => {
    const { restoredFor, openIds: alreadyOpen } = get();
    if (restoredFor === projectId) return;
    set({ restoredFor: projectId });
    // The worksheet list is what gates the restore, so it can land after the
    // user has already opened something (the `?openQueryExec=` deep link, or
    // just a fast click on the tree). Theirs wins.
    if (alreadyOpen.length > 0) return;

    const saved = read(projectId);
    if (!saved) return;

    const openIds = saved.openIds.filter((id) => validIds.includes(id));
    const activeId = saved.activeId !== null && openIds.includes(saved.activeId) ? saved.activeId : (openIds[0] ?? null);
    save(projectId, { openIds, activeId });
    set({ openIds, activeId });
  },
}));
