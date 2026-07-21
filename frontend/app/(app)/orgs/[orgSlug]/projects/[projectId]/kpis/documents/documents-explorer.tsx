"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Drawer } from "@/components/ui/drawer";
import { Input } from "@/components/ui/input";
import { StatusPill } from "@/components/ui/status-pill";
import { SortableTh, sortRows, useTableSort } from "@/components/ui/table-sort";
import {
  useDeleteDocument,
  useDocument,
  useDocuments,
  useTriggerExtractKpis,
  useTriggerExtractText,
  useUploadDocument,
} from "@/hooks/useKpis";
import type { DocResourceSummary, ExtractionStatus } from "@/types/kpis";

type UploadDocumentMutation = ReturnType<typeof useUploadDocument>;

const STATUS_TONE: Record<ExtractionStatus, "neutral" | "warning" | "success" | "error"> = {
  pending: "warning",
  done: "success",
  failed: "error",
};

const POLL_INTERVAL_MS = 2500;

type SortKey = "title" | "file_type" | "extraction_status" | "uploaded_by" | "uploaded_at";

const SORT_ACCESSORS = {
  title: (d: DocResourceSummary) => d.title,
  file_type: (d: DocResourceSummary) => d.file_type,
  extraction_status: (d: DocResourceSummary) => d.extraction_status,
  uploaded_by: (d: DocResourceSummary) => d.uploaded_by_username,
  // Sort the raw ISO timestamp, not the locale string the cell renders.
  uploaded_at: (d: DocResourceSummary) => d.uploaded_at,
};

export function DocumentsExplorer({ orgSlug, projectId }: { orgSlug: string; projectId: number }) {
  const searchParams = useSearchParams();
  const { data: documents, isLoading, error } = useDocuments(projectId, {
    refetchInterval: POLL_INTERVAL_MS,
  });
  const uploadMutation = useUploadDocument(projectId);
  const [viewingId, setViewingId] = useState<number | null>(null);
  const { sort, toggleSort } = useTableSort<SortKey>();

  // Deep-link support for AI Logs' "Scope" links (?openDocument=<id>) — the
  // extracted-text drawer is local useState, not a route, so a fresh browser
  // tab needs this to land on the right document.
  useEffect(() => {
    const documentId = searchParams.get("openDocument");
    if (documentId) setViewingId(Number(documentId));
  }, [searchParams]);
  const [extractKpisError, setExtractKpisError] = useState<string | null>(null);
  const [extractKpisMessage, setExtractKpisMessage] = useState<string | null>(null);
  const extractKpis = useTriggerExtractKpis(projectId);
  const extractText = useTriggerExtractText(projectId);
  const deleteDocument = useDeleteDocument(projectId);

  const handleExtractKpis = async (documentId: number) => {
    setExtractKpisError(null);
    setExtractKpisMessage(null);
    try {
      await extractKpis.mutateAsync({ documentId });
      setExtractKpisMessage("Queued KPI extraction — check the KPI list shortly for new draft KPIs.");
    } catch (e) {
      setExtractKpisError(e instanceof Error ? e.message : "Failed to trigger KPI extraction.");
    }
  };

  return (
    <div className="flex-1 space-y-4 overflow-y-auto p-4">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-lg font-semibold text-foreground">KPI documents</h1>
          <p className="text-sm text-muted-foreground">Upload Word, PDF, or Excel documents to extract KPIs from.</p>
        </div>
        <Link href={`/orgs/${orgSlug}/projects/${projectId}/kpis`}>
          <Button variant="secondary">Back to Business Rules &amp; KPIs</Button>
        </Link>
      </div>

      <UploadForm uploadMutation={uploadMutation} />

      {extractKpisError && <p className="text-sm text-error">{extractKpisError}</p>}
      {extractKpisMessage && <p className="text-sm text-muted-foreground">{extractKpisMessage}</p>}

      {isLoading && <p className="text-sm text-muted-foreground">Loading…</p>}
      {error && <p className="text-sm text-error">{error instanceof Error ? error.message : "Failed to load."}</p>}

      {documents && documents.length === 0 && (
        <p className="text-sm text-muted-foreground">No documents uploaded yet.</p>
      )}

      {documents && documents.length > 0 && (
        <div className="overflow-x-auto rounded-lg border border-border">
          <table className="w-full text-sm">
            <thead className="bg-muted/50 text-left text-xs text-muted-foreground">
              <tr>
                <SortableTh sortKey="title" sort={sort} onToggle={toggleSort} className="px-3 py-2">
                  Title
                </SortableTh>
                <SortableTh sortKey="file_type" sort={sort} onToggle={toggleSort} className="px-3 py-2">
                  Type
                </SortableTh>
                <SortableTh sortKey="extraction_status" sort={sort} onToggle={toggleSort} className="px-3 py-2">
                  Extraction
                </SortableTh>
                <SortableTh sortKey="uploaded_by" sort={sort} onToggle={toggleSort} className="px-3 py-2">
                  Uploaded by
                </SortableTh>
                <SortableTh sortKey="uploaded_at" sort={sort} onToggle={toggleSort} className="px-3 py-2">
                  Uploaded at
                </SortableTh>
                <th className="px-3 py-2" />
              </tr>
            </thead>
            <tbody>
              {sortRows(documents, sort, SORT_ACCESSORS).map((doc: DocResourceSummary) => (
                <tr key={doc.id} className="border-t border-border">
                  <td className="px-3 py-2 font-medium text-foreground">{doc.title}</td>
                  <td className="px-3 py-2 uppercase text-muted-foreground">{doc.file_type}</td>
                  <td className="px-3 py-2">
                    <StatusPill tone={STATUS_TONE[doc.extraction_status]}>{doc.extraction_status}</StatusPill>
                    {doc.extraction_status === "failed" && doc.extraction_error && (
                      <p className="mt-1 max-w-xs text-xs text-error">{doc.extraction_error}</p>
                    )}
                  </td>
                  <td className="px-3 py-2 text-muted-foreground">{doc.uploaded_by_username}</td>
                  <td className="px-3 py-2 text-muted-foreground">
                    {new Date(doc.uploaded_at).toLocaleString()}
                  </td>
                  <td className="px-3 py-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <button
                        type="button"
                        className="text-xs text-primary hover:underline"
                        onClick={() => setViewingId(doc.id)}
                      >
                        View text
                      </button>
                      {doc.extraction_status === "failed" && (
                        <button
                          type="button"
                          className="text-xs text-primary hover:underline"
                          onClick={() => extractText.mutate(doc.id)}
                        >
                          Retry extraction
                        </button>
                      )}
                      {doc.extraction_status === "done" && (
                        <Button
                          variant="secondary"
                          onClick={() => handleExtractKpis(doc.id)}
                          disabled={extractKpis.isPending}
                        >
                          Extract KPIs with AI
                        </Button>
                      )}
                      <button
                        type="button"
                        className="text-xs text-error hover:underline"
                        onClick={() => deleteDocument.mutate(doc.id)}
                      >
                        Delete
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {viewingId && (
        <ExtractedTextDrawer documentId={viewingId} open={viewingId !== null} onOpenChange={() => setViewingId(null)} />
      )}
    </div>
  );
}

function UploadForm({ uploadMutation }: { uploadMutation: UploadDocumentMutation }) {
  const [title, setTitle] = useState("");
  const [error, setError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    const file = fileInputRef.current?.files?.[0];
    if (!file) {
      setError("Choose a file first.");
      return;
    }
    const formData = new FormData();
    formData.set("title", title || file.name);
    formData.set("file", file);
    try {
      await uploadMutation.mutateAsync(formData);
      setTitle("");
      if (fileInputRef.current) fileInputRef.current.value = "";
    } catch (err) {
      setError(err instanceof Error ? err.message : "Upload failed.");
    }
  };

  return (
    <form onSubmit={handleSubmit} className="flex flex-wrap items-end gap-2 rounded-lg border border-dashed border-border p-3">
      {error && <p className="w-full text-sm text-error">{error}</p>}
      <div className="space-y-1">
        <label className="text-sm font-medium text-foreground">Title</label>
        <Input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="e.g. Q3 KPI Definitions" />
      </div>
      <div className="space-y-1">
        <label className="text-sm font-medium text-foreground">File (Word, PDF, or Excel)</label>
        <input
          ref={fileInputRef}
          type="file"
          accept=".doc,.docx,.pdf,.xls,.xlsx"
          className="block text-sm text-foreground file:mr-3 file:rounded-md file:border-0 file:bg-muted file:px-3 file:py-1.5 file:text-sm file:text-foreground"
        />
      </div>
      <Button type="submit" disabled={uploadMutation.isPending}>
        {uploadMutation.isPending ? "Uploading…" : "Upload"}
      </Button>
    </form>
  );
}

function ExtractedTextDrawer({
  documentId,
  open,
  onOpenChange,
}: {
  documentId: number;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const { data: document, isLoading } = useDocument(documentId);
  return (
    <Drawer open={open} onOpenChange={onOpenChange} title={document?.title ?? "Extracted text"}>
      {isLoading && <p className="text-sm text-muted-foreground">Loading…</p>}
      {document && (
        <pre className="whitespace-pre-wrap break-words text-xs text-foreground">
          {document.extracted_text || "(no extracted text)"}
        </pre>
      )}
    </Drawer>
  );
}
