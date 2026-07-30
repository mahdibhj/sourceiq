"use client";

import { useEffect, useRef, useState } from "react";
import { cn } from "@/lib/utils/cn";
import { RelatedKnowledgePanel } from "./related-knowledge-panel";
import { RelevantTablesPanel } from "./relevant-tables-panel";
import { SourceTablesReadPanel } from "./source-tables-read-panel";
import { usePersistentFlag } from "./use-persistent-flag";

// The two halves' split, as the top section's share of the rail. Same
// remembered-size convention as the SQL Dev left panel and the Studio
// editor/results splitter — one number, clamped, restored on mount.
const SPLIT_STORAGE_KEY = "sqldev-context-rail-split";
const DEFAULT_SPLIT = 0.5; // "divide the section by 2"
// Both sections keep enough room for their header plus a row or two; below
// that a section is worth collapsing rather than squinting at.
const MIN_SPLIT = 0.2;
const MAX_SPLIT = 0.8;

const TABLES_OPEN_KEY = "sqldev-context-rail-tables-open";
const KNOWLEDGE_OPEN_KEY = "sqldev-context-rail-knowledge-open";
const SOURCES_OPEN_KEY = "sqldev-context-rail-sources-open";

function ChevronIcon({ open }: { open: boolean }) {
  return (
    <svg
      width="12"
      height="12"
      viewBox="0 0 16 16"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      aria-hidden="true"
      className={cn("transition-transform", open ? "rotate-0" : "-rotate-90")}
    >
      <path d="M4 6l4 4 4-4" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function SectionHeader({
  title,
  open,
  onToggle,
  badge,
}: {
  title: string;
  open: boolean;
  onToggle: () => void;
  badge?: React.ReactNode;
}) {
  return (
    <button
      type="button"
      onClick={onToggle}
      aria-expanded={open}
      className="flex w-full shrink-0 items-center gap-1.5 rounded-md px-1 py-1 text-left text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
    >
      <ChevronIcon open={open} />
      <span className="flex-1 truncate text-[11px] font-semibold uppercase tracking-wide">{title}</span>
      {badge}
    </button>
  );
}

/**
 * The worksheet's right rail, split in two: the tables the agent is shown, and
 * the documented rules those tables carry. Both are "what the next prompt will
 * contain", which is why they live together rather than in separate places.
 *
 * Each half collapses to its header, and the divider between them drags. With
 * one half collapsed the other takes the whole rail and the divider goes away
 * — there is nothing left to trade space with.
 *
 * Below them, a compact "Source tables read" section shows what the SQL itself
 * touches (parsed lineage). It is an outcome rather than prompt context, so it
 * sits outside the split and just caps its own height.
 */
export function ContextRail({
  queryExecId,
  projectId,
  onInsert,
}: {
  queryExecId: number;
  projectId: number;
  onInsert?: (text: string) => void;
}) {
  const [tablesOpen, setTablesOpen] = usePersistentFlag(TABLES_OPEN_KEY, true);
  const [knowledgeOpen, setKnowledgeOpen] = usePersistentFlag(KNOWLEDGE_OPEN_KEY, true);
  const [sourcesOpen, setSourcesOpen] = usePersistentFlag(SOURCES_OPEN_KEY, true);

  const [split, setSplit] = useState(DEFAULT_SPLIT);
  const splitRef = useRef(split);
  splitRef.current = split;
  const containerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const saved = Number(localStorage.getItem(SPLIT_STORAGE_KEY));
    if (saved >= MIN_SPLIT && saved <= MAX_SPLIT) setSplit(saved);
  }, []);

  const bothOpen = tablesOpen && knowledgeOpen;

  const handleResizeStart = (e: React.MouseEvent) => {
    e.preventDefault();
    const container = containerRef.current;
    if (!container) return;
    const startCursor = document.body.style.cursor;
    const startUserSelect = document.body.style.userSelect;
    document.body.style.cursor = "row-resize";
    document.body.style.userSelect = "none";

    const onMouseMove = (moveEvent: MouseEvent) => {
      const rect = container.getBoundingClientRect();
      if (rect.height <= 0) return;
      const ratio = (moveEvent.clientY - rect.top) / rect.height;
      setSplit(Math.min(Math.max(ratio, MIN_SPLIT), MAX_SPLIT));
    };
    const onMouseUp = () => {
      document.body.style.cursor = startCursor;
      document.body.style.userSelect = startUserSelect;
      localStorage.setItem(SPLIT_STORAGE_KEY, String(splitRef.current));
      window.removeEventListener("mousemove", onMouseMove);
      window.removeEventListener("mouseup", onMouseUp);
    };
    window.addEventListener("mousemove", onMouseMove);
    window.addEventListener("mouseup", onMouseUp);
  };

  return (
    <div ref={containerRef} className="flex h-full min-h-0 flex-col">
      <div
        className={cn("flex min-h-0 flex-col", tablesOpen ? (bothOpen ? "" : "flex-1") : "shrink-0")}
        // A percentage only means something while both halves are open;
        // otherwise one is a bare header and the other takes what's left.
        style={bothOpen && tablesOpen ? { height: `${split * 100}%` } : undefined}
      >
        <SectionHeader
          title="Relevant tables"
          open={tablesOpen}
          onToggle={() => setTablesOpen(!tablesOpen)}
        />
        {tablesOpen && (
          <div className="min-h-0 flex-1 pt-1">
            <RelevantTablesPanel queryExecId={queryExecId} projectId={projectId} onInsert={onInsert} />
          </div>
        )}
      </div>

      {bothOpen && (
        <div
          onMouseDown={handleResizeStart}
          role="separator"
          aria-orientation="horizontal"
          aria-label="Resize relevant tables and related knowledge"
          className="my-1 h-1.5 shrink-0 cursor-row-resize touch-none select-none rounded-full hover:bg-primary/30 active:bg-primary/40"
        />
      )}

      <div className={cn("flex min-h-0 flex-col", knowledgeOpen ? "flex-1" : "shrink-0", !bothOpen && "border-t border-border pt-1")}>
        <SectionHeader
          title="Related knowledge"
          open={knowledgeOpen}
          onToggle={() => setKnowledgeOpen(!knowledgeOpen)}
        />
        {knowledgeOpen && (
          <div className="modern-scrollbar min-h-0 flex-1 overflow-y-auto pt-1">
            <RelatedKnowledgePanel queryExecId={queryExecId} />
          </div>
        )}
      </div>

      <div className="mt-1 flex shrink-0 flex-col border-t border-border pt-1">
        <SectionHeader title="Source tables read" open={sourcesOpen} onToggle={() => setSourcesOpen(!sourcesOpen)} />
        {sourcesOpen && (
          <div className="modern-scrollbar max-h-48 overflow-y-auto pt-1">
            <SourceTablesReadPanel queryExecId={queryExecId} projectId={projectId} />
          </div>
        )}
      </div>
    </div>
  );
}
