"use client";

import Link from "next/link";
import { useMemo, useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { StatusPill } from "@/components/ui/status-pill";
import {
  useCreateDocument,
  useArchiveDocument,
  useDeleteDocument,
  useDocTemplates,
  useDocThemes,
  useDocuments,
  useDuplicateDocument,
} from "@/hooks/useDocumentation";
import type { DocLanguage, DocStatus, DocumentListItem } from "@/types/documentation";

const STATUS_TONE: Record<DocStatus, "neutral" | "info" | "success" | "warning"> = {
  draft: "neutral",
  built: "info",
  published: "success",
  archived: "warning",
};

function formatDate(value: string | null): string {
  if (!value) return "—";
  return new Date(value).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}

export function DocumentationExplorer({ projectId, orgSlug }: { projectId: number; orgSlug: string }) {
  const base = `/orgs/${orgSlug}/projects/${projectId}`;
  const { data: documents, isLoading, error } = useDocuments(projectId);
  const duplicate = useDuplicateDocument(projectId);
  const archive = useArchiveDocument(projectId);
  const remove = useDeleteDocument(projectId);
  const [newOpen, setNewOpen] = useState(false);
  // Deleting is permanent (it takes the builds and the exported files with it),
  // so it is the one action on this screen that asks first.
  const [pendingDelete, setPendingDelete] = useState<DocumentListItem | null>(null);

  return (
    <div className="modern-scrollbar flex-1 space-y-6 overflow-y-auto p-4">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h1 className="text-lg font-semibold text-foreground">Documentation</h1>
          <p className="text-sm text-muted-foreground">
            Compose your project&apos;s catalog, KPIs and architecture into a shareable, exportable deliverable.
          </p>
        </div>
        <Button onClick={() => setNewOpen(true)}>New document</Button>
      </div>

      {isLoading && <p className="p-4 text-sm text-muted-foreground">Loading…</p>}
      {error && <p className="p-4 text-sm text-error">Failed to load documents.</p>}

      {!isLoading && !error && documents && documents.length === 0 && (
        <div className="rounded-lg border border-dashed border-border p-10 text-center">
          <p className="text-sm font-medium text-foreground">No documents yet</p>
          <p className="mt-1 text-sm text-muted-foreground">
            Start from a built-in template — Executive Summary, Technical Reference, Data Dictionary and more.
          </p>
          <Button className="mt-4" onClick={() => setNewOpen(true)}>
            New document
          </Button>
        </div>
      )}

      {!isLoading && documents && documents.length > 0 && (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {documents.map((document) => (
            <DocumentCard
              key={document.id}
              document={document}
              href={`${base}/documentation/${document.id}`}
              onDuplicate={() => duplicate.mutate(document.id)}
              onArchive={() => archive.mutate(document.id)}
              onDelete={() => setPendingDelete(document)}
              busy={duplicate.isPending || archive.isPending || remove.isPending}
            />
          ))}
        </div>
      )}

      <NewDocumentDialog open={newOpen} onOpenChange={setNewOpen} projectId={projectId} />

      <Dialog
        open={pendingDelete !== null}
        onOpenChange={(open) => !open && setPendingDelete(null)}
        title="Delete this document?"
      >
        <div className="space-y-3">
          <p className="text-sm text-foreground">
            <span className="font-medium">{pendingDelete?.title}</span> will be deleted permanently, along with its{" "}
            {pendingDelete?.current_version ?? 0} built version(s) and every file already exported from them. This
            cannot be undone.
          </p>
          <p className="text-sm text-muted-foreground">
            To keep it out of the way without losing it, use <span className="font-medium">Archive</span> instead.
          </p>
          <div className="flex justify-end gap-2">
            <Button variant="secondary" onClick={() => setPendingDelete(null)}>
              Cancel
            </Button>
            <Button
              data-testid="doc-delete-confirm"
              className="bg-error text-white hover:bg-error/90"
              onClick={() => {
                if (pendingDelete) remove.mutate(pendingDelete.id);
                setPendingDelete(null);
              }}
              disabled={remove.isPending}
            >
              {remove.isPending ? "Deleting…" : "Delete permanently"}
            </Button>
          </div>
        </div>
      </Dialog>
    </div>
  );
}

function DocumentCard({
  document,
  href,
  onDuplicate,
  onArchive,
  onDelete,
  busy,
}: {
  document: DocumentListItem;
  href: string;
  onDuplicate: () => void;
  onArchive: () => void;
  onDelete: () => void;
  busy: boolean;
}) {
  return (
    <div className="flex flex-col justify-between gap-4 rounded-lg border border-border bg-background p-4">
      <div className="space-y-2">
        <div className="flex items-start justify-between gap-2">
          <h2 className="truncate font-semibold text-foreground" title={document.title}>
            {document.title}
          </h2>
          <StatusPill tone={STATUS_TONE[document.status]}>{document.status}</StatusPill>
        </div>
        {document.subtitle && <p className="truncate text-sm text-muted-foreground">{document.subtitle}</p>}
        <div className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
          <span className="rounded-full bg-muted px-2 py-0.5 capitalize">{document.audience}</span>
          {document.template_name && (
            <span className="rounded-full bg-muted px-2 py-0.5">{document.template_name}</span>
          )}
          <span className="rounded-full bg-muted px-2 py-0.5">
            {document.section_count} section{document.section_count === 1 ? "" : "s"}
          </span>
        </div>
        <p className="text-xs text-muted-foreground">
          {document.current_version
            ? `v${document.current_version} · built ${formatDate(document.last_built_at)}`
            : "Not built yet"}
        </p>
      </div>
      <div className="flex items-center gap-2">
        <Link href={href}>
          <Button variant="secondary" className="px-3 py-1.5 text-xs">
            Open
          </Button>
        </Link>
        <Button variant="ghost" className="px-3 py-1.5 text-xs" onClick={onDuplicate} disabled={busy}>
          Duplicate
        </Button>
        <Button variant="ghost" className="px-3 py-1.5 text-xs" onClick={onArchive} disabled={busy}>
          Archive
        </Button>
        <Button
          variant="ghost"
          data-testid="doc-delete"
          className="px-3 py-1.5 text-xs text-error"
          onClick={onDelete}
          disabled={busy}
        >
          Delete
        </Button>
      </div>
    </div>
  );
}

function NewDocumentDialog({
  open,
  onOpenChange,
  projectId,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  projectId: number;
}) {
  const { data: templates } = useDocTemplates(projectId);
  const { data: themes } = useDocThemes(projectId);
  const createDocument = useCreateDocument(projectId);

  const [title, setTitle] = useState("");
  const [subtitle, setSubtitle] = useState("");
  const [templateId, setTemplateId] = useState<string>("");
  const [themeId, setThemeId] = useState<string>("");
  // The document's language (spec §12.4). It drives the section titles and every
  // label the product writes into the rendered document — not the user's own
  // content, which stays in the language it was authored in.
  const [language, setLanguage] = useState<DocLanguage>("fr");
  const [error, setError] = useState<string | null>(null);

  // Default the selects once the reference data lands.
  const resolvedTemplateId = templateId || (templates && templates.length > 0 ? String(templates[0].id) : "");
  const resolvedThemeId = themeId || (themes && themes.length > 0 ? String(themes[0].id) : "");
  const selectedTemplate = useMemo(
    () => templates?.find((t) => String(t.id) === resolvedTemplateId),
    [templates, resolvedTemplateId]
  );

  const reset = () => {
    setTitle("");
    setSubtitle("");
    setTemplateId("");
    setThemeId("");
    setLanguage("fr");
    setError(null);
  };

  const handleSubmit = async () => {
    setError(null);
    if (!selectedTemplate || !resolvedThemeId) {
      setError("Pick a template and a theme.");
      return;
    }
    try {
      await createDocument.mutateAsync({
        title: title.trim(),
        subtitle: subtitle.trim() || undefined,
        template: selectedTemplate.id,
        theme: Number(resolvedThemeId),
        audience: selectedTemplate.audience,
        language,
      });
      reset();
      onOpenChange(false);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to create document.");
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange} title="New document">
      <div className="space-y-3">
        {error && <p className="text-sm text-error">{error}</p>}

        <div className="space-y-1">
          <label className="text-sm font-medium text-foreground">Title</label>
          <Input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Delivery documentation" />
        </div>

        <div className="space-y-1">
          <label className="text-sm font-medium text-foreground">Subtitle (optional)</label>
          <Input value={subtitle} onChange={(e) => setSubtitle(e.target.value)} placeholder="Q3 handover" />
        </div>

        <div className="space-y-1">
          <label className="text-sm font-medium text-foreground">Template</label>
          <Select
            data-testid="doc-template"
            value={resolvedTemplateId}
            onChange={(e) => setTemplateId(e.target.value)}
          >
            {templates?.map((template) => (
              <option key={template.id} value={template.id}>
                {template.name} · {template.section_count} sections
              </option>
            ))}
          </Select>
          {selectedTemplate?.description && (
            <p className="text-xs text-muted-foreground">{selectedTemplate.description}</p>
          )}
        </div>

        <div className="space-y-1">
          <label className="text-sm font-medium text-foreground">Theme</label>
          <Select value={resolvedThemeId} onChange={(e) => setThemeId(e.target.value)}>
            {themes?.map((theme) => (
              <option key={theme.id} value={theme.id}>
                {theme.name}
              </option>
            ))}
          </Select>
        </div>

        <div className="space-y-1">
          <label className="text-sm font-medium text-foreground">Language</label>
          <Select
            data-testid="doc-language"
            value={language}
            onChange={(e) => setLanguage(e.target.value as DocLanguage)}
          >
            <option value="fr">Français</option>
            <option value="en">English</option>
          </Select>
          <p className="text-xs text-muted-foreground">
            Sets the section titles and the labels of the generated document. Your own content — table and KPI
            descriptions, rich text — stays in the language it was written in.
          </p>
        </div>

        <div className="flex justify-end gap-2 pt-1">
          <Button variant="secondary" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          {/* Also gated on the reference data: the selects render empty until
              templates/themes land, and clicking Create before then could only
              ever produce "Pick a template and a theme." */}
          <Button
            onClick={handleSubmit}
            disabled={!title.trim() || !selectedTemplate || !resolvedThemeId || createDocument.isPending}
          >
            {createDocument.isPending ? "Creating…" : "Create"}
          </Button>
        </div>
      </div>
    </Dialog>
  );
}
