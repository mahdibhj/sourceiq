"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { useExports, useRequestExport } from "@/hooks/useDocumentation";
import { downloadExport } from "@/lib/actions/documentation";
import type { DocExportFormat, DocExportItem } from "@/types/documentation";

function base64ToBlob(base64: string, contentType: string): Blob {
  const binary = atob(base64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
  return new Blob([bytes], { type: contentType });
}

// The two formats a client is actually handed. `html` and `md` still exist on
// the API; they're not offered here.
const EXPORT_FORMATS: { format: DocExportFormat; label: string }[] = [
  { format: "pdf", label: "PDF" },
  { format: "docx", label: "Word" },
];

export function ExportPanel({ documentId, title }: { documentId: number; title: string }) {
  const [open, setOpen] = useState(false);
  const [downloadingId, setDownloadingId] = useState<number | null>(null);
  // The export the user just asked for, waited on so its file downloads by
  // itself the moment Celery finishes it.
  const [awaitedId, setAwaitedId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const request = useRequestExport(documentId);
  // Not a history list (the menu is two buttons and nothing else) — this is read only to watch the requested
  // export's status, since it already polls while anything is pending. Past
  // exports stay on the server; re-exporting is one click.
  const { data: exports } = useExports(documentId);

  const handleDownload = useCallback(
    async (item: DocExportItem) => {
      setDownloadingId(item.id);
      try {
        const result = await downloadExport(item.id);
        if (!result.ok) {
          setError(result.error);
          return;
        }
        const blob = base64ToBlob(result.data.base64, result.data.contentType);
        const url = URL.createObjectURL(blob);
        const anchor = window.document.createElement("a");
        anchor.href = url;
        anchor.download = `${title || "document"}.${item.format}`;
        anchor.click();
        URL.revokeObjectURL(url);
      } finally {
        setDownloadingId(null);
      }
    },
    [title]
  );

  // Ids already auto-downloaded. A ref, not state: React re-runs effects in
  // development (StrictMode), and downloading the same file twice is visible
  // to the user in a way most double-effects aren't.
  const autoDownloaded = useRef<Set<number>>(new Set());

  // `useExports` polls every 2s while anything is pending, so this fires as
  // soon as the render finishes.
  useEffect(() => {
    if (awaitedId === null) return;
    const item = (exports ?? []).find((candidate) => candidate.id === awaitedId);
    if (!item) return;
    if (item.status === "failed") {
      setError(item.error_message || "Export failed.");
      setAwaitedId(null);
      return;
    }
    if (item.status === "ready" && !autoDownloaded.current.has(item.id)) {
      autoDownloaded.current.add(item.id);
      setAwaitedId(null);
      void handleDownload(item);
    }
  }, [awaitedId, exports, handleDownload]);

  const handleExport = async (format: DocExportFormat) => {
    setError(null);
    try {
      const item = await request.mutateAsync(format);
      setAwaitedId(item.id);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to start export.");
    }
  };

  const awaitedFormat = EXPORT_FORMATS.find(
    (option) => option.format === (exports ?? []).find((item) => item.id === awaitedId)?.format
  )?.label;
  const busy = request.isPending || awaitedId !== null || downloadingId !== null;

  return (
    <div className="relative">
      {/* shrink-0 + whitespace-nowrap: this sits in the header's flex row, and
          without them the label wrapped onto a second line on narrow screens. */}
      <Button variant="secondary" className="shrink-0 whitespace-nowrap" onClick={() => setOpen((v) => !v)}>
        Export ▾
      </Button>
      {open && (
        <div className="absolute right-0 z-20 mt-1 w-64 rounded-lg border border-border bg-background p-2 shadow-lg">
          <div className="flex gap-2">
            {EXPORT_FORMATS.map((option) => (
              <Button
                key={option.format}
                variant="ghost"
                className="flex-1 whitespace-nowrap text-xs"
                disabled={busy}
                onClick={() => handleExport(option.format)}
              >
                {option.label}
              </Button>
            ))}
          </div>

          {busy && (
            <p className="px-1 pt-2 text-xs text-muted-foreground">
              {downloadingId !== null
                ? "Downloading…"
                : `Preparing ${awaitedFormat ?? "your export"}… the download starts on its own.`}
            </p>
          )}
          {error && <p className="px-1 pt-2 text-xs text-error">{error}</p>}
        </div>
      )}
    </div>
  );
}
