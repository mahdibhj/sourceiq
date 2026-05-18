import { act, fireEvent, render, renderHook, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { SortableTh, sortRows, useTableSort } from "./table-sort";

type Row = { name: string; count: number; ready: boolean; note: string | null };

const rows: Row[] = [
  { name: "table_10", count: 3, ready: false, note: null },
  { name: "table_2", count: 30, ready: true, note: "b" },
  { name: "Table_1", count: 3, ready: false, note: "a" },
];

const accessors = {
  name: (r: Row) => r.name,
  count: (r: Row) => r.count,
  ready: (r: Row) => r.ready,
  note: (r: Row) => r.note,
};

const names = (result: Row[]) => result.map((r) => r.name);

describe("useTableSort", () => {
  it("cycles a column asc → desc → unsorted", () => {
    const { result } = renderHook(() => useTableSort<"name">());
    expect(result.current.sort).toBeNull();

    act(() => result.current.toggleSort("name"));
    expect(result.current.sort).toEqual({ key: "name", direction: "asc" });

    act(() => result.current.toggleSort("name"));
    expect(result.current.sort).toEqual({ key: "name", direction: "desc" });

    act(() => result.current.toggleSort("name"));
    expect(result.current.sort).toBeNull();
  });

  it("switching to another column restarts at ascending", () => {
    const { result } = renderHook(() => useTableSort<"name" | "count">());

    act(() => result.current.toggleSort("name"));
    act(() => result.current.toggleSort("name"));
    act(() => result.current.toggleSort("count"));

    expect(result.current.sort).toEqual({ key: "count", direction: "asc" });
  });
});

describe("sortRows", () => {
  it("returns the original order when unsorted", () => {
    expect(sortRows(rows, null, accessors)).toBe(rows);
  });

  it("sorts strings case-insensitively and numerically within the text", () => {
    expect(names(sortRows(rows, { key: "name", direction: "asc" }, accessors))).toEqual([
      "Table_1",
      "table_2",
      "table_10",
    ]);
  });

  it("sorts numbers numerically, not lexically", () => {
    expect(names(sortRows(rows, { key: "count", direction: "asc" }, accessors))).toEqual([
      "table_10",
      "Table_1",
      "table_2",
    ]);
  });

  it("sorts booleans false before true", () => {
    const sorted = sortRows(rows, { key: "ready", direction: "asc" }, accessors);
    expect(sorted[sorted.length - 1].ready).toBe(true);
  });

  it("keeps blanks last in both directions", () => {
    expect(names(sortRows(rows, { key: "note", direction: "asc" }, accessors)).at(-1)).toBe("table_10");
    expect(names(sortRows(rows, { key: "note", direction: "desc" }, accessors)).at(-1)).toBe("table_10");
  });

  it("is stable — tied rows keep their incoming order", () => {
    expect(names(sortRows(rows, { key: "count", direction: "asc" }, accessors)).slice(0, 2)).toEqual([
      "table_10",
      "Table_1",
    ]);
  });

  it("does not mutate the input array", () => {
    const original = [...rows];
    sortRows(rows, { key: "name", direction: "desc" }, accessors);
    expect(rows).toEqual(original);
  });

  it("leaves rows untouched when the active key has no accessor", () => {
    expect(sortRows(rows, { key: "name", direction: "asc" }, {})).toBe(rows);
  });
});

describe("SortableTh", () => {
  it("reports its direction via aria-sort and toggles on click", () => {
    const { rerender } = render(
      <table>
        <thead>
          <tr>
            <SortableTh sortKey="name" sort={null} onToggle={() => {}}>
              Name
            </SortableTh>
          </tr>
        </thead>
      </table>
    );
    expect(screen.getByRole("columnheader")).toHaveAttribute("aria-sort", "none");

    rerender(
      <table>
        <thead>
          <tr>
            <SortableTh sortKey="name" sort={{ key: "name", direction: "desc" }} onToggle={() => {}}>
              Name
            </SortableTh>
          </tr>
        </thead>
      </table>
    );
    expect(screen.getByRole("columnheader")).toHaveAttribute("aria-sort", "descending");
  });

  it("makes the whole header cell the click target, not just the label", () => {
    render(
      <table>
        <thead>
          <tr>
            <SortableTh sortKey="name" sort={null} onToggle={() => {}} className="px-3 py-2 font-medium">
              Name
            </SortableTh>
          </tr>
        </thead>
      </table>
    );

    const cell = screen.getByRole("columnheader");
    const button = screen.getByRole("button", { name: "Name" });

    // The cell gives up its own padding so the button can span it edge to edge.
    expect(cell).toHaveClass("p-0");
    expect(button).toHaveClass("w-full", "px-3", "py-2", "font-medium");
    // The pointer cursor is the app-wide `button` rule in globals.css, which
    // jsdom doesn't load — nothing to assert on the element itself.
  });

  it("calls onToggle with its own key", () => {
    let toggled: string | null = null;
    render(
      <table>
        <thead>
          <tr>
            <SortableTh sortKey="count" sort={null} onToggle={(k) => (toggled = k)}>
              Count
            </SortableTh>
          </tr>
        </thead>
      </table>
    );

    fireEvent.click(screen.getByRole("button", { name: "Count" }));
    expect(toggled).toBe("count");
  });
});
