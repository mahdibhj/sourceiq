"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { SortableRow, SortableRows } from "@/components/ui/sortable-row";
import { StatusPill } from "@/components/ui/status-pill";
import {
  useBuildDocument,
  useCreateSection,
  useDeleteSection,
  useDocument,
  useDocumentPreview,
  useDocumentationCoverage,
  useReorderSections,
  useScopeDatasources,
  useScopeDomains,
  useUpdateDocument,
  useUpdateSection,
} from "@/hooks/useDocumentation";
import { BLOCK_CATALOG, BLOCK_DEFS, blockLabel } from "@/lib/documentation/blocks";
import { cn } from "@/lib/utils/cn";
import { ExportPanel } from "./export-panel";
import { Select } from "@/components/ui/select";
import type { DocLanguage, DocSectionItem } from "@/types/documentation";

export function DocumentEditor({
  documentId,
  projectId,
  base,
}: {
  documentId: number;
  projectId: number;
  base: string;
}) {
  const { data: document, isLoading, error } = useDocument(documentId);
  const { data: previewHtml, isFetching: previewLoading } = useDocumentPreview(documentId, true);
  const { data: coverage } = useDocumentationCoverage(projectId);
  const build = useBuildDocument(projectId);
  const reorder = useReorderSections(documentId);
  const updateSection = useUpdateSection(documentId);
  const updateDocument = useUpdateDocument(projectId);

  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [paletteOpen, setPaletteOpen] = useState(false);
  // The preview scrolls to the section you click in the outline. Carries a
  // nonce as well as the anchor so clicking the *same* row again re-scrolls —
  // after reading further down the preview, that's the natural way back.
  const [scrollTo, setScrollTo] = useState<{ anchor: string; nonce: number } | null>(null);

  const selectSection = (section: DocSectionItem) => {
    setSelectedId(section.id);
    // An excluded section isn't rendered into the document, so there is no
    // anchor to reach — the row is struck through, which already says so.
    if (section.is_included) {
      setScrollTo((current) => ({ anchor: `section-${section.id}`, nonce: (current?.nonce ?? 0) + 1 }));
    }
  };

  if (isLoading) return <p className="p-4 text-sm text-muted-foreground">Loading…</p>;
  if (error || !document) return <p className="p-4 text-sm text-error">Failed to load document.</p>;

  const sections = [...(document.sections ?? [])].sort((a, b) => a.ordinal_position - b.ordinal_position);
  const selected = sections.find((s) => s.id === selectedId) ?? null;

  return (
    <div className="flex h-[calc(100vh-3rem)] flex-col gap-4">
      <div className="flex items-center justify-between gap-4">
        <div className="min-w-0">
          <Link href={`${base}/documentation`} className="text-xs text-muted-foreground hover:text-foreground">
            ← Documentation
          </Link>
          <div className="flex items-center gap-2">
            <h1 className="truncate text-lg font-semibold text-foreground">{document.title}</h1>
            <StatusPill tone={document.status === "built" ? "info" : "neutral"}>{document.status}</StatusPill>
            {document.current_version && (
              <span className="rounded-full bg-muted px-2 py-0.5 text-xs text-muted-foreground">
                v{document.current_version}
              </span>
            )}
          </div>
        </div>
        <div className="flex items-center gap-3">
          {coverage && (
            <span
              className="rounded-full bg-muted px-3 py-1 text-xs font-medium text-muted-foreground"
              title={`${coverage.score.tables_documented}/${coverage.score.tables_total} tables documented`}
            >
              Coverage {coverage.score.percent}%
            </span>
          )}
          {/* Language (spec §12.4) — switches every label the product writes
              into the document, and the default title of any section still
              carrying one. Changing it re-renders the live preview; the next
              Build freezes it into the snapshot. */}
          <Select
            data-testid="doc-language-switch"
            aria-label="Document language"
            value={document.language}
            onChange={(e) =>
              updateDocument.mutate({
                documentId,
                input: { language: e.target.value as DocLanguage },
              })
            }
            className="w-32"
          >
            <option value="fr">Français</option>
            <option value="en">English</option>
          </Select>
          <ExportPanel documentId={documentId} title={document.title} />
          <Button onClick={() => build.mutate(documentId)} disabled={build.isPending}>
            {build.isPending ? "Building…" : "Build"}
          </Button>
        </div>
      </div>

      <div className="grid min-h-0 flex-1 grid-cols-[230px_1fr_280px] gap-4">
        {/* Outline */}
        <aside className="flex min-h-0 flex-col rounded-lg border border-border">
          <div className="flex items-center justify-between border-b border-border px-3 py-2">
            <span className="text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">Outline</span>
            <button
              type="button"
              onClick={() => setPaletteOpen(true)}
              className="rounded-md px-1.5 text-sm text-muted-foreground hover:bg-muted hover:text-foreground"
              title="Add section"
            >
              + Add
            </button>
          </div>
          <div className="modern-scrollbar min-h-0 flex-1 overflow-y-auto p-1">
            <SortableRows
              items={sections.map((s) => String(s.id))}
              onReorder={(order) => reorder.mutate(order.map(Number))}
            >
              <table className="w-full">
                <tbody>
                  {sections.map((section) => (
                    <SortableRow
                      key={section.id}
                      id={String(section.id)}
                      onClick={() => selectSection(section)}
                      className={cn(
                        "cursor-pointer",
                        selectedId === section.id ? "bg-primary/10" : "hover:bg-muted"
                      )}
                    >
                      <td className="py-1.5 pr-2">
                        <div className="flex items-center gap-2">
                          <input
                            type="checkbox"
                            checked={section.is_included}
                            onClick={(e) => e.stopPropagation()}
                            onChange={(e) =>
                              updateSection.mutate({
                                sectionId: section.id,
                                input: { is_included: e.target.checked },
                              })
                            }
                          />
                          <span
                            className={`truncate text-sm ${
                              section.is_included ? "text-foreground" : "text-muted-foreground line-through"
                            }`}
                          >
                            {section.title || blockLabel(section.block_type)}
                          </span>
                        </div>
                      </td>
                    </SortableRow>
                  ))}
                </tbody>
              </table>
            </SortableRows>
          </div>
        </aside>

        {/* Preview */}
        <div className="min-h-0 overflow-hidden rounded-lg border border-border bg-muted">
          {previewLoading && !previewHtml ? (
            <p className="p-4 text-sm text-muted-foreground">Rendering preview…</p>
          ) : (
            <DocumentPreviewFrame html={previewHtml ?? ""} scrollTo={scrollTo} />
          )}
        </div>

        {/* Inspector */}
        <aside className="modern-scrollbar min-h-0 overflow-y-auto rounded-lg border border-border p-3">
          {selected ? (
            <SectionInspector
              key={selected.id}
              section={selected}
              projectId={projectId}
              onChange={(input) => updateSection.mutate({ sectionId: selected.id, input })}
              onDelete={() => {
                setSelectedId(null);
              }}
              documentId={documentId}
            />
          ) : (
            <p className="text-sm text-muted-foreground">Select a section to edit it.</p>
          )}
        </aside>
      </div>

      <AddSectionDialog
        open={paletteOpen}
        onOpenChange={setPaletteOpen}
        documentId={documentId}
        onAdded={(section) => setSelectedId(section.id)}
      />
    </div>
  );
}

function SectionInspector({
  section,
  projectId,
  documentId,
  onChange,
  onDelete,
}: {
  section: DocSectionItem;
  projectId: number;
  documentId: number;
  onChange: (input: { title?: string; body_markdown?: string; is_included?: boolean; config?: Record<string, unknown> }) => void;
  onDelete: () => void;
}) {
  const def = BLOCK_DEFS[section.block_type];
  const deleteSection = useDeleteSection(documentId);
  const { data: datasources } = useScopeDatasources(projectId);
  const { data: domains } = useScopeDomains();

  const [title, setTitle] = useState(section.title);
  const [body, setBody] = useState(section.body_markdown);

  const config = (section.config ?? {}) as { scope?: { datasource_ids?: number[]; domain_ids?: number[] }; limit?: number };
  const scopeIds: number[] =
    def?.scope === "datasource" ? config.scope?.datasource_ids ?? [] : config.scope?.domain_ids ?? [];
  const scopeOptions = def?.scope === "datasource" ? datasources : domains;
  const scopeKey = def?.scope === "datasource" ? "datasource_ids" : "domain_ids";

  const toggleScope = (id: number) => {
    const next = scopeIds.includes(id) ? scopeIds.filter((x) => x !== id) : [...scopeIds, id];
    onChange({ config: { ...config, scope: { ...(config.scope ?? {}), [scopeKey]: next } } });
  };

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <span className="text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
          {blockLabel(section.block_type)}
        </span>
        {def && !def.implemented && (
          <span className="rounded-full bg-warning/10 px-2 py-0.5 text-[10px] text-warning">soon</span>
        )}
      </div>

      <div className="space-y-1">
        <label className="text-xs font-medium text-foreground">Title</label>
        <Input
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          onBlur={() => title !== section.title && onChange({ title })}
          placeholder={blockLabel(section.block_type)}
        />
      </div>

      <label className="flex items-center gap-2 text-sm text-foreground">
        <input
          type="checkbox"
          checked={section.is_included}
          onChange={(e) => onChange({ is_included: e.target.checked })}
        />
        Included in the document
      </label>

      {def?.hasBody && (
        <div className="space-y-1">
          <label className="text-xs font-medium text-foreground">Content (Markdown)</label>
          <textarea
            value={body}
            onChange={(e) => setBody(e.target.value)}
            onBlur={() => body !== section.body_markdown && onChange({ body_markdown: body })}
            rows={8}
            className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
            placeholder="Write in Markdown…"
          />
        </div>
      )}

      {def?.hasLimit && (
        <div className="space-y-1">
          <label className="text-xs font-medium text-foreground">Max tables</label>
          <Input
            type="number"
            defaultValue={config.limit ?? ""}
            onBlur={(e) => {
              const value = e.target.value ? Number(e.target.value) : undefined;
              onChange({ config: { ...config, limit: value } });
            }}
            placeholder="150"
          />
        </div>
      )}

      {def?.scope && (
        <div className="space-y-1">
          <label className="text-xs font-medium text-foreground">
            Scope — {def.scope === "datasource" ? "data sources" : "KPI domains"}
          </label>
          <p className="text-[11px] text-muted-foreground">Leave all unchecked to include everything.</p>
          <div className="space-y-1 rounded-lg border border-border p-2">
            {(scopeOptions ?? []).map((option) => (
              <label key={option.id} className="flex items-center gap-2 text-sm text-foreground">
                <input type="checkbox" checked={scopeIds.includes(option.id)} onChange={() => toggleScope(option.id)} />
                <span className="truncate">{option.name}</span>
              </label>
            ))}
            {scopeOptions && scopeOptions.length === 0 && (
              <p className="text-xs text-muted-foreground">None available.</p>
            )}
          </div>
        </div>
      )}

      <Button
        variant="ghost"
        className="w-full text-error"
        onClick={() => {
          deleteSection.mutate(section.id);
          onDelete();
        }}
      >
        Delete section
      </Button>
    </div>
  );
}

function AddSectionDialog({
  open,
  onOpenChange,
  documentId,
  onAdded,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  documentId: number;
  onAdded: (section: DocSectionItem) => void;
}) {
  const createSection = useCreateSection(documentId);

  const add = async (blockType: string) => {
    try {
      const section = await createSection.mutateAsync({ block_type: blockType });
      onAdded(section);
      onOpenChange(false);
    } catch {
      // surfaced by the mutation error state; keep the palette open
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange} title="Add a section" size="lg">
      <div className="modern-scrollbar max-h-[60vh] space-y-4 overflow-y-auto">
        {BLOCK_CATALOG.map((group) => (
          <div key={group.group}>
            <p className="mb-1 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
              {group.group}
            </p>
            <div className="grid grid-cols-2 gap-2">
              {group.blocks.map((block) => (
                <button
                  key={block.type}
                  type="button"
                  disabled={createSection.isPending}
                  onClick={() => add(block.type)}
                  className="flex items-center justify-between rounded-lg border border-border px-3 py-2 text-left text-sm text-foreground hover:bg-muted disabled:opacity-50"
                >
                  <span>{block.label}</span>
                  {!block.implemented && <span className="text-[10px] text-warning">soon</span>}
                </button>
              ))}
            </div>
          </div>
        ))}
      </div>
    </Dialog>
  );
}

/**
 * The live preview.
 *
 * Served from a `blob:` URL rather than `srcDoc` — with `srcDoc` the framed
 * document has no URL of its own (`about:srcdoc`), so the browser resolves a
 * `#section-12` link in the table of contents against the *parent* page and
 * navigates the iframe to the editor route instead of scrolling: the preview was
 * replaced by a nested copy of the whole app. A blob URL is a real same-origin
 * document, so in-document anchors behave like anchors again.
 */
function DocumentPreviewFrame({
  html,
  scrollTo,
}: {
  html: string;
  /** Anchor to bring into view — `{ anchor: "section-12", nonce }`, set by
   * clicking a row in the outline. */
  scrollTo: { anchor: string; nonce: number } | null;
}) {
  const frameRef = useRef<HTMLIFrameElement>(null);
  const url = useMemo(() => URL.createObjectURL(new Blob([html], { type: "text/html" })), [html]);
  // Every new html string mints a new object URL; release the previous one or
  // the tab keeps every revision of the document alive until it is closed.
  useEffect(() => () => URL.revokeObjectURL(url), [url]);

  // Reaching into the framed document is allowed precisely because the preview
  // is served from a blob URL rather than `srcDoc`: a blob document is
  // same-origin with the page that created it (see the note above).
  const scrollToAnchor = useCallback(() => {
    if (!scrollTo) return;
    frameRef.current?.contentDocument?.getElementById(scrollTo.anchor)?.scrollIntoView({
      behavior: "smooth",
      block: "start",
    });
  }, [scrollTo]);

  useEffect(() => {
    scrollToAnchor();
  }, [scrollToAnchor]);

  return (
    <iframe
      ref={frameRef}
      src={url}
      title="Document preview"
      // Same-origin (so the outline can scroll it) but never scripted: the
      // HTML is rendered server-side from user and LLM content, and a blob
      // document would otherwise run any script it held with the app's full
      // privileges.
      sandbox="allow-same-origin"
      // Two triggers, because either can come first: clicking the outline
      // scrolls a frame that's already loaded, while a preview that re-renders
      // (after an edit, or a click made before the first render finished)
      // arrives as a fresh document that has to be scrolled on load — without
      // which every edit would silently throw the reader back to page one.
      onLoad={scrollToAnchor}
      className="h-full w-full border-0 bg-white"
    />
  );
}
