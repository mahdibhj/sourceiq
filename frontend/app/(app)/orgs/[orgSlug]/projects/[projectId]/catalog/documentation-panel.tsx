"use client";

import { useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { StatusPill } from "@/components/ui/status-pill";
import { SortableTh, sortRows, useTableSort } from "@/components/ui/table-sort";
import {
  useAddDocumentFromText,
  useAddDocumentFromUrl,
  useDeleteDocument,
  useDocuments,
  useReanalyzeDocument,
  useUploadDocument,
} from "@/hooks/useKnowledge";
import type { AnalysisStatus, DsDocumentSummary, UsageTag } from "@/types/knowledge";
import { DocumentDrawer } from "./document-drawer";

// Ingestion runs through Celery (extract -> section -> analyze), so the row a
// user just created is `pending` for a few seconds. Same client-side poll the
// introspection and profiling actions already use, not a bespoke progress bar.
const POLL_INTERVAL_MS = 2500;
const POLL_DURATION_MS = 90000;

const USAGE_TAG_LABELS: Record<UsageTag, string> = {
  catalog_doc: "Schema Explorer",
  relationships: "Relations",
  kpi: "Business Rules & KPIs",
  sql_dev: "SQL Intelligence",
  deliverable: "Deliverable",
  other: "Other",
};

type DocSortKey = "title" | "content_type" | "analysis_status" | "usage_tags" | "insight_count";

const DOC_SORT_ACCESSORS = {
  title: (d: DsDocumentSummary) => d.title,
  content_type: (d: DsDocumentSummary) => d.content_type,
  analysis_status: (d: DsDocumentSummary) => d.analysis_status,
  // The cell is a chip list; sort by its rendered labels so the order matches
  // what's on screen, and by count first so untagged documents group together.
  usage_tags: (d: DsDocumentSummary) =>
    d.usage_tags.map((tag) => USAGE_TAG_LABELS[tag] ?? tag).sort().join(", "),
  insight_count: (d: DsDocumentSummary) => d.insight_count,
};

const STATUS_TONE: Record<AnalysisStatus, "success" | "warning" | "error" | "info" | "neutral"> = {
  pending: "neutral",
  extracting: "info",
  analyzing: "info",
  analyzed: "success",
  failed: "error",
};

const STATUS_LABEL: Record<AnalysisStatus, string> = {
  pending: "Queued",
  extracting: "Reading",
  analyzing: "Analyzing",
  analyzed: "Analyzed",
  failed: "Failed",
};

function DocumentRow({
  document,
  datasourceId,
  onOpen,
}: {
  document: DsDocumentSummary;
  datasourceId: number;
  onOpen: () => void;
}) {
  const reanalyze = useReanalyzeDocument(datasourceId);
  const remove = useDeleteDocument(datasourceId);

  return (
    <tr className="border-b border-border last:border-0">
      <td className="py-2 pr-3">
        <button type="button" className="text-left font-medium hover:underline" onClick={onOpen}>
          {document.title}
        </button>
        {document.summary ? (
          <p className="mt-0.5 line-clamp-2 text-xs text-muted-foreground">{document.summary}</p>
        ) : null}
        {document.analysis_status === "failed" && document.extraction_error ? (
          <p className="mt-0.5 text-xs text-error">{document.extraction_error}</p>
        ) : null}
        {/* Truncation is reported, never silent (DATASOURCE_KNOWLEDGE.md). */}
        {document.analysis_status === "analyzed" && document.analysis_error ? (
          <p className="mt-0.5 text-xs text-warning">{document.analysis_error}</p>
        ) : null}
      </td>
      <td className="py-2 pr-3 text-xs uppercase text-muted-foreground">{document.content_type}</td>
      <td className="py-2 pr-3">
        <StatusPill tone={STATUS_TONE[document.analysis_status]}>
          {STATUS_LABEL[document.analysis_status]}
        </StatusPill>
      </td>
      <td className="py-2 pr-3">
        <div className="flex flex-wrap gap-1">
          {document.usage_tags.map((tag) => (
            <span key={tag} className="rounded bg-muted px-1.5 py-0.5 text-[11px] text-muted-foreground">
              {USAGE_TAG_LABELS[tag] ?? tag}
            </span>
          ))}
        </div>
      </td>
      <td className="py-2 pr-3 text-sm">
        {document.insight_count > 0 ? (
          <button type="button" className="hover:underline" onClick={onOpen}>
            {document.insight_count}
            {document.pending_insight_count > 0 ? (
              <span className="ml-1 text-warning">· {document.pending_insight_count} to review</span>
            ) : null}
          </button>
        ) : (
          <span className="text-muted-foreground">—</span>
        )}
      </td>
      <td className="py-2 text-right">
        <Button
          variant="ghost"
          onClick={() => reanalyze.mutate({ documentId: document.id, refetch: document.source_kind === "url" })}
          disabled={reanalyze.isPending}
        >
          Re-analyze
        </Button>
        <Button variant="ghost" onClick={() => remove.mutate(document.id)} disabled={remove.isPending}>
          Delete
        </Button>
      </td>
    </tr>
  );
}

export function DocumentationPanel({ datasourceId }: { datasourceId: number }) {
  const [polling, setPolling] = useState(false);
  const { data: documents, isLoading, error } = useDocuments(datasourceId, {
    refetchInterval: polling ? POLL_INTERVAL_MS : false,
  });
  const upload = useUploadDocument(datasourceId);
  const addUrl = useAddDocumentFromUrl(datasourceId);
  const addText = useAddDocumentFromText(datasourceId);

  const fileInput = useRef<HTMLInputElement>(null);
  const [url, setUrl] = useState("");
  const [textTitle, setTextTitle] = useState("");
  const [text, setText] = useState("");
  const [textOpen, setTextOpen] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [openDocumentId, setOpenDocumentId] = useState<number | null>(null);
  const { sort, toggleSort } = useTableSort<DocSortKey>();

  const startPolling = () => {
    setPolling(true);
    setTimeout(() => setPolling(false), POLL_DURATION_MS);
  };

  const run = async (fn: () => Promise<unknown>, fallback: string) => {
    setActionError(null);
    try {
      await fn();
      startPolling();
    } catch (e) {
      setActionError(e instanceof Error ? e.message : fallback);
    }
  };

  const handleFiles = async (files: FileList | null) => {
    if (!files?.length) return;
    for (const file of Array.from(files)) {
      const formData = new FormData();
      formData.append("file", file);
      await run(() => upload.mutateAsync(formData), "Upload failed.");
    }
    if (fileInput.current) fileInput.current.value = "";
  };

  return (
    <section className="space-y-4">
      <div>
        <h3 className="text-sm font-semibold">Documentation</h3>
        <p className="text-xs text-muted-foreground">
          Attach the client&apos;s own documentation (PDF, Word, Excel, a wiki page, a screenshot of an ERD). It
          is analyzed into typed rules that the AI agents read when describing tables, classifying relations and
          writing SQL.
        </p>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <input
          ref={fileInput}
          type="file"
          multiple
          className="hidden"
          accept=".pdf,.doc,.docx,.xls,.xlsx,.xlsm,.csv,.txt,.md,.markdown,.html,.htm,.png,.jpg,.jpeg,.webp,.gif"
          onChange={(e) => handleFiles(e.target.files)}
        />
        <Button onClick={() => fileInput.current?.click()} disabled={upload.isPending}>
          {upload.isPending ? "Uploading…" : "Upload files"}
        </Button>
        <div className="flex items-center gap-2">
          <Input
            placeholder="https://wiki.example.com/data-model"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            className="w-72"
          />
          <Button
            variant="secondary"
            disabled={!url.trim() || addUrl.isPending}
            onClick={() =>
              run(async () => {
                await addUrl.mutateAsync({ url: url.trim() });
                setUrl("");
              }, "Failed to read this URL.")
            }
          >
            Add URL
          </Button>
        </div>
        <Button variant="ghost" onClick={() => setTextOpen((open) => !open)}>
          {textOpen ? "Cancel" : "Paste text"}
        </Button>
      </div>

      {textOpen ? (
        <div className="space-y-2 rounded border border-border p-3">
          <Input placeholder="Title" value={textTitle} onChange={(e) => setTextTitle(e.target.value)} />
          <textarea
            className="h-32 w-full rounded border border-border bg-background p-2 text-sm"
            placeholder="Paste documentation here…"
            value={text}
            onChange={(e) => setText(e.target.value)}
          />
          <Button
            disabled={!textTitle.trim() || !text.trim() || addText.isPending}
            onClick={() =>
              run(async () => {
                await addText.mutateAsync({ title: textTitle.trim(), text });
                setTextTitle("");
                setText("");
                setTextOpen(false);
              }, "Failed to save this text.")
            }
          >
            Save
          </Button>
        </div>
      ) : null}

      {actionError ? <p className="text-sm text-error">{actionError}</p> : null}
      {error ? <p className="text-sm text-error">{(error as Error).message}</p> : null}

      {isLoading ? (
        <p className="text-sm text-muted-foreground">Loading…</p>
      ) : documents && documents.length > 0 ? (
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-border text-left text-xs uppercase text-muted-foreground">
              <SortableTh sortKey="title" sort={sort} onToggle={toggleSort} className="py-2 pr-3 font-medium">
                Document
              </SortableTh>
              <SortableTh sortKey="content_type" sort={sort} onToggle={toggleSort} className="py-2 pr-3 font-medium">
                Type
              </SortableTh>
              <SortableTh
                sortKey="analysis_status"
                sort={sort}
                onToggle={toggleSort}
                className="py-2 pr-3 font-medium"
              >
                Status
              </SortableTh>
              <SortableTh sortKey="usage_tags" sort={sort} onToggle={toggleSort} className="py-2 pr-3 font-medium">
                Useful for
              </SortableTh>
              <SortableTh sortKey="insight_count" sort={sort} onToggle={toggleSort} className="py-2 pr-3 font-medium">
                Insights
              </SortableTh>
              <th />
            </tr>
          </thead>
          <tbody>
            {sortRows(documents, sort, DOC_SORT_ACCESSORS).map((document) => (
              <DocumentRow
                key={document.id}
                document={document}
                datasourceId={datasourceId}
                onOpen={() => setOpenDocumentId(document.id)}
              />
            ))}
          </tbody>
        </table>
      ) : (
        <p className="text-sm text-muted-foreground">No documentation attached to this datasource yet.</p>
      )}

      <DocumentDrawer
        documentId={openDocumentId}
        datasourceId={datasourceId}
        onClose={() => setOpenDocumentId(null)}
      />
    </section>
  );
}
