"use client";

import { useEffect } from "react";
import { createPortal } from "react-dom";
import type { PreviewSample } from "@/types/sqldev";
import { ResultGrid } from "./result-grid";

/** "Select top 100 rows" from the object tree's right-click menu — a
 * throwaway peek, not tied to any QueryExec, dismissed the same way as
 * every other overlay in this app (X, Escape, or a backdrop click). */
export function QuickPreviewModal({
  tableLabel,
  sample,
  loading,
  error,
  onClose,
}: {
  tableLabel: string;
  sample: PreviewSample | null;
  loading: boolean;
  error: string | null;
  onClose: () => void;
}) {
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [onClose]);

  return createPortal(
    <div className="fixed inset-0 z-50 flex items-center justify-center p-6">
      <div className="absolute inset-0 bg-black/30" onClick={onClose} />
      <div className="relative flex max-h-[80vh] w-full max-w-3xl flex-col gap-3 rounded-lg border border-border bg-background p-5 shadow-lg">
        <div className="flex items-center justify-between gap-2">
          <h2 className="truncate text-sm font-semibold text-foreground">Top 100 rows — {tableLabel}</h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="shrink-0 rounded-md p-1 text-muted-foreground hover:bg-muted hover:text-foreground"
          >
            ✕
          </button>
        </div>
        <div className="modern-scrollbar min-h-0 flex-1 overflow-auto">
          {loading && <p className="text-sm text-muted-foreground">Running…</p>}
          {error && <p className="text-sm text-error">{error}</p>}
          {!loading && !error && sample && <ResultGrid sample={sample} />}
        </div>
      </div>
    </div>,
    document.body
  );
}
