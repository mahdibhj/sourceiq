"use client";

import { useCallback, useEffect, useImperativeHandle, useRef, useState } from "react";
import { format } from "sql-formatter";
import { Button } from "@/components/ui/button";
import { formatterLanguageFor } from "@/lib/sql/dialects";
import { cn } from "@/lib/utils/cn";
import {
  useFinalizeQueryExec,
  usePreviewQueryExec,
  useQueryExec,
  useUpdateQueryExec,
} from "@/hooks/useSqldev";
import { ResultGrid } from "./result-grid";
import { StudioSqlEditor, type StudioSqlEditorHandle } from "./studio-sql-editor";

// Studio mode's editor/results split — same drag-to-resize convention as the
// SQL Dev left panel and components/ui/drawer.tsx (one remembered size,
// clamped, restored from localStorage on mount), just on the vertical axis.
const EDITOR_HEIGHT_STORAGE_KEY = "sqldev-studio-editor-height";
const DEFAULT_EDITOR_HEIGHT = 340; // matches the fixed height Studio shipped with
const MIN_EDITOR_HEIGHT = 120;
// Leaves room for the results pane's own toolbar row, so the splitter can't be
// dragged to a point where the "Run"/"Save" buttons are unreachable.
const MIN_RESULTS_HEIGHT = 140;

function FormatIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <path d="M2 3h12M2 6.5h8M2 10h12M2 13.5h8" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" />
    </svg>
  );
}

function CommentIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <path d="M6 3 3 13M12 3 9 13" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" />
    </svg>
  );
}

function IndentIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <path d="M2 3h12M6 8h8M2 13h12" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" />
      <path d="M2 6.3 4 8l-2 1.7" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function OutdentIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <path d="M2 3h12M6 8h8M2 13h12" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" />
      <path d="M4 6.3 2 8l2 1.7" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

/** Insert-at-cursor over whichever SQL editor is currently mounted — the
 * CodeMirror one in Studio, the plain textarea in Normal. The right rail's
 * drag-drop and double-click-to-insert go through this rather than knowing
 * which mode is active. */
export type SqlInsertHandle = {
  insertAtCursor: (text: string) => void;
};

export function QueryExecWorksheet({
  queryExecId,
  projectId,
  mode = "normal",
  editorRef,
  sqlInsertRef,
}: {
  queryExecId: number;
  projectId: number;
  /** "studio" swaps the plain textareas for the syntax-highlighted CodeMirror
   * editor (SQL Studio), relabels Preview -> Run with a Ctrl/Cmd+Enter
   * shortcut, adds a Format SQL button, and drops the "switch to Chat first"
   * gate — Studio mode is a pure write-it-yourself editing view for
   * whatever query is already open, per SQL_DEV.md §14. */
  mode?: "normal" | "studio";
  editorRef?: React.RefObject<StudioSqlEditorHandle | null>;
  sqlInsertRef?: React.RefObject<SqlInsertHandle | null>;
}) {
  const { data: queryExec, isLoading } = useQueryExec(queryExecId);

  const preview = usePreviewQueryExec(queryExecId);
  const update = useUpdateQueryExec(queryExecId, projectId);
  const finalize = useFinalizeQueryExec(queryExecId, projectId);

  const [localSourceSql, setLocalSourceSql] = useState("");

  // Reset the local copy only when the server's SQL changes, not on every
  // refetch of the worksheet.
  const serverSourceSql = queryExec?.source_sql;
  useEffect(() => {
    if (serverSourceSql !== undefined) setLocalSourceSql(serverSourceSql);
  }, [serverSourceSql]);

  // Normal mode's Source SQL box. Studio swaps it for CodeMirror, which keeps
  // its own handle (`editorRef`) — `sqlInsertRef` below papers over the two.
  const sourceTextareaRef = useRef<HTMLTextAreaElement>(null);

  /** Splices `text` in at the caret (replacing any selection) and leaves the
   * caret after it, so several inserts in a row read left to right. Kept in
   * React state rather than written to the DOM: the textarea is controlled,
   * and a direct write would be reverted on the next render. */
  const insertIntoTextarea = useCallback((text: string) => {
    const el = sourceTextareaRef.current;
    if (!el) return;
    const start = el.selectionStart ?? localSourceSql.length;
    const end = el.selectionEnd ?? start;
    setLocalSourceSql(localSourceSql.slice(0, start) + text + localSourceSql.slice(end));
    const caret = start + text.length;
    // After React has re-rendered with the new value — setting it before that
    // puts the caret back where the old value ended.
    requestAnimationFrame(() => {
      el.focus();
      el.setSelectionRange(caret, caret);
    });
  }, [localSourceSql]);

  useImperativeHandle(
    sqlInsertRef,
    () => ({
      insertAtCursor: (text: string) =>
        mode === "studio" ? editorRef?.current?.insertAtCursor(text) : insertIntoTextarea(text),
    }),
    // `insertIntoTextarea` changes with `localSourceSql`: the textarea path
    // splices into it, so a stale closure would drop every edit made since
    // the last insert.
    [mode, editorRef, insertIntoTextarea]
  );

  const [editorHeight, setEditorHeight] = useState(DEFAULT_EDITOR_HEIGHT);
  const editorHeightRef = useRef(editorHeight);
  editorHeightRef.current = editorHeight;
  const paneRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const saved = Number(localStorage.getItem(EDITOR_HEIGHT_STORAGE_KEY));
    if (saved > 0) setEditorHeight(saved);
  }, []);

  const handleSplitterDragStart = (e: React.MouseEvent) => {
    e.preventDefault();
    const startCursor = document.body.style.cursor;
    const startUserSelect = document.body.style.userSelect;
    document.body.style.cursor = "row-resize";
    document.body.style.userSelect = "none";

    const startY = e.clientY;
    const startHeight = editorHeightRef.current;
    // Measured once per drag, not per move — the pane doesn't change size
    // mid-drag, and reading layout on every mousemove would thrash.
    const paneHeight = paneRef.current?.getBoundingClientRect().height ?? 0;
    const maxHeight = Math.max(MIN_EDITOR_HEIGHT, paneHeight - MIN_RESULTS_HEIGHT);

    const onMouseMove = (moveEvent: MouseEvent) => {
      const next = startHeight + (moveEvent.clientY - startY);
      setEditorHeight(Math.min(Math.max(next, MIN_EDITOR_HEIGHT), maxHeight));
    };
    const onMouseUp = () => {
      document.body.style.cursor = startCursor;
      document.body.style.userSelect = startUserSelect;
      localStorage.setItem(EDITOR_HEIGHT_STORAGE_KEY, String(editorHeightRef.current));
      window.removeEventListener("mousemove", onMouseMove);
      window.removeEventListener("mouseup", onMouseUp);
    };
    window.addEventListener("mousemove", onMouseMove);
    window.addEventListener("mouseup", onMouseUp);
  };

  if (isLoading || !queryExec) {
    return <p className="p-4 text-sm text-muted-foreground">Loading…</p>;
  }

  const sourceDirty = localSourceSql !== queryExec.source_sql;
  const hasStarted = queryExec.messages.length > 0 || queryExec.source_sql.length > 0;

  const handlePreview = async () => {
    if (sourceDirty) {
      await update.mutateAsync({ source_sql: localSourceSql });
    }
    await preview.mutateAsync();
  };

  const handleFormatSource = () => {
    setLocalSourceSql((sql) => format(sql, { language: formatterLanguageFor(queryExec.dialect_code) }));
  };

  return (
    // Studio mode splits into two independently-scrolling panes (editor above,
    // results below) so the splitter has something to move; Normal mode stays
    // one long scrolling column.
    <div
      ref={paneRef}
      className={cn(
        "flex flex-1 flex-col p-4",
        mode === "studio" ? "gap-3 overflow-hidden" : "modern-scrollbar gap-4 overflow-y-auto"
      )}
    >
      {!hasStarted && mode === "normal" ? (
        <p className="text-sm text-muted-foreground">
          Switch the left panel to &ldquo;Chat&rdquo; and generate SQL to start editing this worksheet.
        </p>
      ) : (
        <div
          className={cn("grid grid-cols-1 gap-4", mode === "studio" && "shrink-0")}
          style={mode === "studio" ? { height: editorHeight } : undefined}
        >
          <div className="flex min-h-0 flex-col gap-2">
            <div className="flex items-center justify-between">
              <label className="text-xs font-medium text-muted-foreground">Source SQL ({queryExec.dialect_name})</label>
              <div className="flex items-center gap-2">
                {mode === "studio" && (
                  <>
                    <Button
                      variant="secondary"
                      className="p-1.5"
                      title="Format SQL"
                      aria-label="Format SQL"
                      onClick={handleFormatSource}
                    >
                      <FormatIcon />
                    </Button>
                    <Button
                      variant="secondary"
                      className="p-1.5"
                      title="Toggle line comment (Ctrl/Cmd+/)"
                      aria-label="Comment"
                      onClick={() => editorRef?.current?.toggleComment()}
                    >
                      <CommentIcon />
                    </Button>
                    <Button
                      variant="secondary"
                      className="p-1.5"
                      title="Outdent selection"
                      aria-label="Outdent"
                      onClick={() => editorRef?.current?.indent("less")}
                    >
                      <OutdentIcon />
                    </Button>
                    <Button
                      variant="secondary"
                      className="p-1.5"
                      title="Indent selection"
                      aria-label="Indent"
                      onClick={() => editorRef?.current?.indent("more")}
                    >
                      <IndentIcon />
                    </Button>
                  </>
                )}
                {mode !== "studio" && sourceDirty && (
                  <Button
                    variant="secondary"
                    className="px-2 py-1 text-xs"
                    onClick={() => update.mutate({ source_sql: localSourceSql })}
                  >
                    Save edits
                  </Button>
                )}
              </div>
            </div>
            {mode === "studio" ? (
              <div className="min-h-0 flex-1">
                <StudioSqlEditor
                  ref={editorRef}
                  value={localSourceSql}
                  onChange={setLocalSourceSql}
                  dialectCode={queryExec.dialect_code}
                  onExecute={handlePreview}
                />
              </div>
            ) : (
              <textarea
                ref={sourceTextareaRef}
                value={localSourceSql}
                onChange={(e) => setLocalSourceSql(e.target.value)}
                // Dropping a table from the right rail. Handled explicitly
                // rather than left to the browser's native text drop: this
                // textarea is controlled, so a native drop's DOM write races
                // React's next render. The browser moves the caret to follow
                // the pointer during the drag, so `selectionStart` is already
                // the drop point by the time this fires.
                onDrop={(e) => {
                  const text = e.dataTransfer.getData("text/plain");
                  if (!text) return;
                  e.preventDefault();
                  insertIntoTextarea(text);
                }}
                rows={14}
                spellCheck={false}
                className="modern-scrollbar w-full flex-1 rounded-lg border border-border bg-muted/10 px-3 py-2 font-mono text-xs text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
              />
            )}
          </div>
        </div>
      )}

      {mode === "studio" && (
        <div
          onMouseDown={handleSplitterDragStart}
          role="separator"
          aria-orientation="horizontal"
          aria-label="Resize SQL editor"
          className="h-1.5 shrink-0 cursor-row-resize touch-none select-none rounded-full bg-border/50 transition-colors hover:bg-primary/30 active:bg-primary/40"
        />
      )}

      {(queryExec.source_sql || localSourceSql) && (
        <div className={cn("space-y-2", mode === "studio" && "modern-scrollbar min-h-0 flex-1 overflow-y-auto")}>
          <div className="flex flex-wrap items-center gap-2">
            <Button variant={mode === "studio" ? "primary" : "secondary"} onClick={handlePreview} disabled={preview.isPending}>
              {preview.isPending ? "Running…" : mode === "studio" ? "Run ▶" : "Preview"}
            </Button>
            <Button
              variant="secondary"
              onClick={() => finalize.mutate()}
              disabled={!queryExec.can_finalize || sourceDirty || finalize.isPending}
            >
              {mode === "studio" ? "Save" : "Mark as final"}
            </Button>
          </div>

          {queryExec.execution_log && (
            <pre className="whitespace-pre-wrap rounded-lg border border-error/30 bg-error/5 p-3 text-xs text-error">
              {queryExec.execution_log}
            </pre>
          )}
          {queryExec.preview_sample && <ResultGrid sample={queryExec.preview_sample} />}
        </div>
      )}
    </div>
  );
}
