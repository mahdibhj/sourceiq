"use client";

import { useState } from "react";
import { cn } from "@/lib/utils/cn";

/**
 * Click-to-sort column headers for the app's hand-rolled `<table>`s.
 *
 * Deliberately a hook + a `<th>` component rather than a full table component:
 * every table in this codebase writes its own `<table>`/`<thead>`/`<tbody>`
 * markup with per-screen classes, inline editing, drag handles and row-click
 * navigation, and none of that should have to move to adopt sorting. Same
 * split as `SortableRow` (`sortable-row.tsx`), which owns drag mechanics only.
 *
 * Sorting is a pure view overlay — it never persists and never writes back. On
 * the two screens whose row order is itself a saved per-user preference (KPIs,
 * Master Data), an active sort takes precedence over the stored order and drag
 * is suspended; cycling the header back to unsorted restores it untouched.
 */

export type SortDirection = "asc" | "desc";
export type SortState<K extends string = string> = { key: K; direction: SortDirection } | null;
export type SortValue = string | number | boolean | Date | null | undefined;

/**
 * asc → desc → unsorted. The third state matters: it's the only way back to a
 * table's own default order (a saved drag-reorder, a backend `ordering`), which
 * no amount of clicking could otherwise reproduce.
 */
export function useTableSort<K extends string = string>(initial: SortState<K> = null) {
  const [sort, setSort] = useState<SortState<K>>(initial);

  const toggleSort = (key: K) =>
    setSort((current) =>
      current?.key !== key
        ? { key, direction: "asc" }
        : current.direction === "asc"
          ? { key, direction: "desc" }
          : null
    );

  return { sort, toggleSort, setSort };
}

function isEmpty(value: SortValue): boolean {
  return value === null || value === undefined || value === "";
}

function compare(a: SortValue, b: SortValue): number {
  if (typeof a === "number" && typeof b === "number") return a - b;
  if (typeof a === "boolean" && typeof b === "boolean") return Number(a) - Number(b);
  if (a instanceof Date && b instanceof Date) return a.getTime() - b.getTime();
  // `numeric` so "table_10" lands after "table_2" instead of before it (schema
  // and column names here are full of trailing digits); `base` so casing alone
  // doesn't split otherwise-identical names apart.
  return String(a).localeCompare(String(b), undefined, { numeric: true, sensitivity: "base" });
}

/**
 * `accessors` maps each sortable column key to the value to sort it by — the
 * underlying value, not the rendered cell (sort a status column by its enum, a
 * date column by its timestamp, a count by the number).
 */
export function sortRows<T, K extends string>(
  rows: T[],
  sort: SortState<K>,
  accessors: Partial<Record<K, (row: T) => SortValue>>
): T[] {
  if (!sort) return rows;
  const accessor = accessors[sort.key];
  if (!accessor) return rows;

  const factor = sort.direction === "asc" ? 1 : -1;
  // `Array#sort` is stable, so rows that tie keep the order they came in with.
  return [...rows].sort((a, b) => {
    const av = accessor(a);
    const bv = accessor(b);
    // Blanks sink in *both* directions — an empty description is "no value",
    // not a value that sorts before "A". So this comparison escapes `factor`.
    const blanks = Number(isEmpty(av)) - Number(isEmpty(bv));
    if (blanks !== 0) return blanks;
    if (isEmpty(av)) return 0;
    return factor * compare(av, bv);
  });
}

function SortIndicator({ direction }: { direction: SortDirection | null }) {
  return (
    <svg
      width="10"
      height="10"
      viewBox="0 0 10 10"
      fill="none"
      aria-hidden="true"
      className={cn(
        "shrink-0 transition-opacity",
        direction ? "text-primary opacity-100" : "opacity-0 group-hover:opacity-40"
      )}
    >
      <path
        d={direction === "desc" ? "M2 4l3 3 3-3" : "M2 6l3-3 3 3"}
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

/**
 * Drop-in replacement for a `<th>`: same `className` slot, plus a click target
 * and the arrow. The arrow's box is always laid out (hidden, not absent) so the
 * header row doesn't jump width when a column becomes the sorted one.
 *
 * The caller's `className` (padding, font) goes on the *button*, not the `<th>`
 * — the cell itself is stripped to `p-0` so the button fills the whole header
 * zone, padding included. Clicking anywhere in the column header sorts it, not
 * just the label text.
 */
export function SortableTh<K extends string>({
  sortKey,
  sort,
  onToggle,
  className,
  children,
}: {
  sortKey: K;
  sort: SortState<K>;
  onToggle: (key: K) => void;
  className?: string;
  children: React.ReactNode;
}) {
  const active = sort?.key === sortKey;
  const direction = active ? sort.direction : null;

  return (
    <th className="p-0" aria-sort={direction ? (direction === "asc" ? "ascending" : "descending") : "none"}>
      <button
        type="button"
        onClick={() => onToggle(sortKey)}
        title={
          direction === "asc"
            ? "Sorted ascending — click for descending"
            : direction === "desc"
              ? "Sorted descending — click to clear"
              : "Click to sort ascending"
        }
        className={cn(
          // The pointer cursor comes from the app-wide `button` rule in
          // `globals.css`, not from a utility here.
          "group flex w-full items-center gap-1 text-left transition-colors hover:bg-foreground/5 hover:text-foreground",
          active && "text-foreground",
          className
        )}
      >
        <span className="min-w-0 truncate">{children}</span>
        <SortIndicator direction={direction} />
      </button>
    </th>
  );
}
