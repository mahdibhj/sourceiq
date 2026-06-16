"use client";

import { cn } from "@/lib/utils/cn";

/** One numbered step of the New datasource drawer (FRONTEND_SCREENS.md §4.2).
 *
 * Three states, because a form that reveals itself has to answer three
 * questions at a glance: what did I already decide (`collapsed`, with its
 * answer on the row), what am I deciding now (`expanded`), and what is still
 * to come (`locked` — shown, never hidden, so the length of the form is never
 * a surprise). */
export type StepState = "locked" | "collapsed" | "expanded";

export function FormStep({
  index,
  title,
  summary,
  state,
  done,
  onToggle,
  children,
}: {
  index: number;
  title: string;
  /** The decision made in this step, shown on the collapsed row. */
  summary?: string;
  state: StepState;
  done?: boolean;
  onToggle: () => void;
  children: React.ReactNode;
}) {
  const marker = (
    <span
      className={cn(
        "flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-xs font-medium transition-colors",
        done
          ? "bg-success text-white"
          : state === "expanded"
            ? "border-2 border-primary text-primary"
            : "border border-border text-muted-foreground"
      )}
      aria-hidden
    >
      {done ? (
        <svg viewBox="0 0 16 16" className="h-3.5 w-3.5" fill="none" stroke="currentColor" strokeWidth={2.5}>
          <path d="M3.5 8.5l3 3 6-7" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      ) : (
        index
      )}
    </span>
  );

  if (state === "locked") {
    return (
      <div
        aria-disabled
        className="flex items-center gap-3 rounded-lg border border-dashed border-border px-3 py-2.5 opacity-55"
      >
        {marker}
        <span className="text-sm text-muted-foreground">{title}</span>
      </div>
    );
  }

  if (state === "collapsed") {
    return (
      <button
        type="button"
        onClick={onToggle}
        aria-expanded={false}
        className="group flex w-full items-center gap-3 rounded-lg border border-border bg-muted/30 px-3 py-2.5 text-left transition-colors hover:border-primary/50 hover:bg-muted/60"
      >
        {marker}
        <span className="text-sm font-medium text-foreground">{title}</span>
        {summary && (
          <span className="ml-auto min-w-0 truncate text-xs text-muted-foreground" title={summary}>
            {summary}
          </span>
        )}
        <span className={cn("text-xs text-primary", summary ? "shrink-0" : "ml-auto")}>Change</span>
      </button>
    );
  }

  return (
    <div className="rounded-lg border border-primary/40 bg-primary/[0.02] p-3">
      <button
        type="button"
        onClick={onToggle}
        aria-expanded
        className="flex w-full items-center gap-3 text-left"
      >
        {marker}
        <span className="text-sm font-medium text-foreground">{title}</span>
      </button>
      <div className="mt-3 space-y-4">{children}</div>
    </div>
  );
}
