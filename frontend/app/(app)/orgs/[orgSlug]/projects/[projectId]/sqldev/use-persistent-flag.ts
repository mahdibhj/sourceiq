"use client";

import { useEffect, useState } from "react";

/**
 * A boolean remembered in `localStorage`.
 *
 * Same convention as the sidebar collapse and the drawer width: the stored
 * value is read in an effect, not in the `useState` initializer, because these
 * are `"use client"` components that still get server-rendered on first paint
 * — `localStorage` doesn't exist there, and seeding state from it would
 * hydrate a different tree than the server sent.
 */
export function usePersistentFlag(key: string, fallback: boolean) {
  const [value, setValue] = useState(fallback);

  useEffect(() => {
    const stored = localStorage.getItem(key);
    if (stored !== null) setValue(stored === "true");
  }, [key]);

  const update = (next: boolean) => {
    setValue(next);
    localStorage.setItem(key, String(next));
  };

  return [value, update] as const;
}
