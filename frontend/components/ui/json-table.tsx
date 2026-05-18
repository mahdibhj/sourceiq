"use client";

// A generic, recursive JSON-to-table renderer — used instead of a raw
// `<pre>{JSON.stringify(...)}</pre>` dump by every bare page in this app (`/catalog-data`, `/get-answer-result`, `/execute-query-result`
// — see each page's own comment for why they're bare pages to begin with).
// A plain object renders as a two-column key/value table; an array of
// objects renders as a real data table (columns = the union of keys across
// every row, in first-seen order, so a slightly inconsistent shape doesn't
// crash); an array of scalars renders as a single-column list. Any cell
// whose value is itself an array or object doesn't render inline — it
// becomes an "N items" pill that opens a *new browser window* showing that
// value with this exact same renderer (openInNewWindow below), so a deeply
// nested export (e.g. Catalog Data's `columns` group) never turns into an
// unreadable wall of nested tables in one view.
//
// The array/object payload for a click-to-expand pill can't travel through
// the URL (arbitrarily large — an array of hundreds of catalog rows would
// blow past any browser's URL length limit), and there's no backend endpoint
// for "this exact sub-value" to re-fetch from. Instead it's written to
// `localStorage` (shared across tabs in the same origin, unlike
// `sessionStorage`) under a fresh key, and `/json-view` — the one page that
// reads it back — is opened with that key in its query string.

import { useState } from "react";
import { cn } from "@/lib/utils/cn";

const EXPAND_KEY_PREFIX = "json-table-expand:";
const MAX_KEPT_EXPAND_KEYS = 20;

function humanizeKey(key: string): string {
  return key
    .replace(/_/g, " ")
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

// Keeps localStorage from growing unbounded across a long session — each
// expand click prunes down to the most recent MAX_KEPT_EXPAND_KEYS entries
// first, oldest (by the timestamp baked into the key itself) evicted first.
function pruneOldExpandKeys() {
  const keys = Object.keys(window.localStorage)
    .filter((k) => k.startsWith(EXPAND_KEY_PREFIX))
    .sort();
  const excess = keys.length - MAX_KEPT_EXPAND_KEYS + 1;
  for (let i = 0; i < excess; i++) window.localStorage.removeItem(keys[i]);
}

function openInNewWindow(data: unknown, title: string) {
  pruneOldExpandKeys();
  const key = `${EXPAND_KEY_PREFIX}${Date.now()}-${Math.random().toString(36).slice(2)}`;
  window.localStorage.setItem(key, JSON.stringify({ data, title }));
  window.open(`/json-view?key=${encodeURIComponent(key)}`, "_blank", "noopener,noreferrer");
}

export function readExpandedJson(key: string): { data: unknown; title: string } | null {
  const raw = window.localStorage.getItem(key);
  if (!raw) return null;
  try {
    return JSON.parse(raw);
  } catch {
    return null;
  }
}

function ExternalLinkIcon() {
  return (
    <svg width="11" height="11" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <path d="M6.5 2.5H3a1 1 0 0 0-1 1V13a1 1 0 0 0 1 1h9.5a1 1 0 0 0 1-1V9.5" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" />
      <path d="M9.5 1.5H14.5V6.5" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M14 2 7.5 8.5" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" />
    </svg>
  );
}

function ExpandPill({ value, label }: { value: unknown[] | Record<string, unknown>; label: string }) {
  const count = Array.isArray(value) ? value.length : Object.keys(value).length;
  const noun = Array.isArray(value) ? `item${count === 1 ? "" : "s"}` : `field${count === 1 ? "" : "s"}`;
  return (
    <button
      type="button"
      onClick={() => openInNewWindow(value, label)}
      className="inline-flex items-center gap-1 rounded-md border border-primary/30 bg-primary/10 px-2 py-0.5 text-xs font-medium text-primary transition-colors hover:bg-primary/20"
    >
      {count} {noun}
      <ExternalLinkIcon />
    </button>
  );
}

function Cell({ value, label }: { value: unknown; label: string }) {
  if (value === null || value === undefined || value === "") {
    return <span className="text-muted-foreground italic">—</span>;
  }
  if (Array.isArray(value)) {
    if (value.length === 0) return <span className="text-muted-foreground italic">Empty</span>;
    return <ExpandPill value={value} label={label} />;
  }
  if (isPlainObject(value)) {
    if (Object.keys(value).length === 0) return <span className="text-muted-foreground italic">Empty</span>;
    return <ExpandPill value={value} label={label} />;
  }
  if (typeof value === "boolean") {
    return <span className={value ? "text-success" : "text-muted-foreground"}>{value ? "Yes" : "No"}</span>;
  }
  return <span>{String(value)}</span>;
}

function ArrayOfObjectsTable({ rows, caption }: { rows: Record<string, unknown>[]; caption?: string }) {
  const columns: string[] = [];
  const seen = new Set<string>();
  for (const row of rows) {
    for (const key of Object.keys(row)) {
      if (!seen.has(key)) {
        seen.add(key);
        columns.push(key);
      }
    }
  }

  return (
    <div className="space-y-1.5">
      {caption && <p className="text-xs text-muted-foreground">{caption}</p>}
      <div className="modern-scrollbar overflow-x-auto rounded-lg border border-border">
        <table className="w-full border-collapse text-left text-sm">
          <thead>
            <tr className="border-b border-border bg-muted">
              {columns.map((col) => (
                <th key={col} className="whitespace-nowrap px-3 py-2 font-medium text-muted-foreground">
                  {humanizeKey(col)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, i) => (
              <tr key={i} className={cn("border-b border-border last:border-0", i % 2 === 1 && "bg-muted/40")}>
                {columns.map((col) => (
                  <td key={col} className="px-3 py-2 align-top">
                    <Cell value={row[col]} label={`${humanizeKey(col)} (row ${i + 1})`} />
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function ScalarArrayTable({ items }: { items: unknown[] }) {
  return (
    <div className="modern-scrollbar overflow-x-auto rounded-lg border border-border">
      <table className="w-full border-collapse text-left text-sm">
        <tbody>
          {items.map((item, i) => (
            <tr key={i} className={cn("border-b border-border last:border-0", i % 2 === 1 && "bg-muted/40")}>
              <td className="px-3 py-2">
                <Cell value={item} label={`Item ${i + 1}`} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function KeyValueTable({ obj }: { obj: Record<string, unknown> }) {
  const entries = Object.entries(obj);
  return (
    <div className="modern-scrollbar overflow-x-auto rounded-lg border border-border">
      <table className="w-full border-collapse text-left text-sm">
        <tbody>
          {entries.map(([key, value], i) => (
            <tr key={key} className={cn("border-b border-border last:border-0", i % 2 === 1 && "bg-muted/40")}>
              <th className="w-1/3 whitespace-nowrap px-3 py-2 align-top font-medium text-muted-foreground">
                {humanizeKey(key)}
              </th>
              <td className="px-3 py-2 align-top">
                <Cell value={value} label={humanizeKey(key)} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

// The one entry point every page above renders instead of a raw JSON dump.
// `caption` (ArrayOfObjectsTable only) is a small note above the table, e.g.
// row-count/truncation for a query result.
export function JsonTable({ data, caption }: { data: unknown; caption?: string }) {
  if (data === null || data === undefined) {
    return <span className="text-sm text-muted-foreground italic">No data.</span>;
  }
  if (Array.isArray(data)) {
    if (data.length === 0) return <span className="text-sm text-muted-foreground italic">Empty.</span>;
    if (data.every((item) => isPlainObject(item))) {
      return <ArrayOfObjectsTable rows={data as Record<string, unknown>[]} caption={caption} />;
    }
    return <ScalarArrayTable items={data} />;
  }
  if (isPlainObject(data)) {
    return <KeyValueTable obj={data} />;
  }
  return <p className="text-sm">{String(data)}</p>;
}

// A small header used by every bare page above a JsonTable — title + an
// optional muted subtitle (e.g. which datasource/node this is), consistent
// chrome so /catalog-data, /get-answer-result, /execute-query-result and
// /json-view all read as one family of page instead of four one-offs.
export function JsonPageSection({ title, subtitle, children }: { title: string; subtitle?: string; children: React.ReactNode }) {
  const [collapsed, setCollapsed] = useState(false);
  return (
    <section className="space-y-2">
      <button
        type="button"
        onClick={() => setCollapsed((c) => !c)}
        className="flex w-full items-center justify-between text-left"
      >
        <div>
          <h2 className="text-sm font-semibold tracking-wide text-foreground uppercase">{title}</h2>
          {subtitle && <p className="text-xs text-muted-foreground">{subtitle}</p>}
        </div>
        <span className="text-xs text-muted-foreground">{collapsed ? "Show" : "Hide"}</span>
      </button>
      {!collapsed && children}
    </section>
  );
}
