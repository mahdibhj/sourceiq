import { create } from "zustand";

/** Lets a screen ask the project shell to get out of the way — today only SQL
 * Studio mode (SQL_DEV.md §15), which is full-viewport and wants the project
 * sidebar gone entirely, not merely painted over.
 *
 * A store rather than a prop or a context provider because the two ends are on
 * opposite sides of a server/client boundary: `ProjectSidebar` is rendered by
 * the project's server-component layout, while the screen that asks for the
 * chrome to go is a client component several routes deep, with no prop path
 * between them.
 *
 * Every setter must be paired with a reset on unmount — a screen that leaves
 * while hidden would otherwise strand the user with no navigation.
 */
type AppChromeState = {
  sidebarHidden: boolean;
  setSidebarHidden: (hidden: boolean) => void;
};

export const useAppChromeStore = create<AppChromeState>((set) => ({
  sidebarHidden: false,
  setSidebarHidden: (hidden) => set({ sidebarHidden: hidden }),
}));
