"use client";

import {
  DndContext,
  type DragEndEvent,
  KeyboardSensor,
  PointerSensor,
  closestCenter,
  useSensor,
  useSensors,
} from "@dnd-kit/core";
import {
  SortableContext,
  arrayMove,
  sortableKeyboardCoordinates,
  useSortable,
  verticalListSortingStrategy,
} from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import { useEffect, useState } from "react";
import { Dialog } from "@/components/ui/dialog";
import { cn } from "@/lib/utils/cn";
import type { IncrementValueStep } from "@/types/agentsStudio";

// A Get Answer/Execute Query/Catalog Data node nested in the exact same
// ForEach as the Incremental Variable being edited — the "direct relation"
// restriction, computed in workflow-canvas.tsx's
// NodeInspector. `nodeType` disambiguates same-labeled nodes of different
// types and drives which optgroup a candidate renders under below.
export type RelatedItemNode = { id: string; label: string; nodeType: "get_answer" | "execute_query" | "catalog_data" };
// The single ForEach this Incremental Variable is nested inside — its own
// current loop item is itself a selectable "related item" (mirrors Prompt
// Builder's own "for_each" source exactly).
// `attributeKeys` mirrors JSON Extraction's own Attribute to Extract
// options: that ForEach's resolved Loop Items array's first sample
// element's own top-level keys.
export type RelatedForEachNode = { id: string; label: string; attributeKeys: string[] };

function newStepId() {
  return Math.random().toString(36).slice(2, 10);
}

// Shared between the step-list row and the live preview so both always agree
// on what a step "means" — a node that's since been removed, or is no
// longer nested in this same loop, falls through to the "no longer
// available" case rather than crashing.
function stepSummary(step: IncrementValueStep, relatedNodes: RelatedItemNode[], forEachNode: RelatedForEachNode | null): string {
  if (step.type === "manual") {
    return step.text.trim() ? step.text.trim() : "(empty text)";
  }
  if (step.nodeType === "for_each") {
    if (forEachNode && forEachNode.label === step.nodeLabel) {
      const attributeLabel = step.loopItemAttribute ?? "select an attribute";
      return `${attributeLabel} · ${forEachNode.label}`;
    }
    return "Reference no longer available";
  }
  const relatedNode = relatedNodes.find((n) => n.label === step.nodeLabel && n.nodeType === step.nodeType);
  return relatedNode ? relatedNode.label : "Reference no longer available";
}

// Incremental Variable's "Increment Value Editor" — an ordered, drag-reorderable list of steps that assemble
// *one iteration's own element* — "Manual text" (free text) or "Related
// Item" (another node's real data, restricted to a Get Answer/Execute
// Query/Catalog Data node nested in this exact same ForEach, or the
// ForEach's own current loop item attribute). Deliberately close to Get
// Answer's own Prompt Builder in both shape and UI, since the underlying
// need is identical. Edits apply immediately via `onChange` (setConfigField
// under the hood), same as every other node config field in this inspector
// — there's no separate "save" step inside the modal itself.
export function IncrementValueDialog({
  open,
  onOpenChange,
  steps,
  onChange,
  relatedNodes,
  forEachNode,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  steps: IncrementValueStep[];
  onChange: (steps: IncrementValueStep[]) => void;
  relatedNodes: RelatedItemNode[];
  forEachNode: RelatedForEachNode | null;
}) {
  const [selectedStepId, setSelectedStepId] = useState<string | null>(steps[0]?.id ?? null);
  const [addMenuOpen, setAddMenuOpen] = useState(false);

  useEffect(() => {
    if (open) setSelectedStepId(steps[0]?.id ?? null);
    // Only re-derive the selection when the modal *opens* — re-running this
    // on every steps change would yank the selection back to the first step
    // right after adding/reordering one, fighting the user's own click.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const selectedStep = steps.find((s) => s.id === selectedStepId) ?? null;

  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 4 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates })
  );

  const handleDragEnd = (event: DragEndEvent) => {
    const { active, over } = event;
    if (!over || active.id === over.id) return;
    const oldIndex = steps.findIndex((s) => s.id === active.id);
    const newIndex = steps.findIndex((s) => s.id === over.id);
    if (oldIndex === -1 || newIndex === -1) return;
    onChange(arrayMove(steps, oldIndex, newIndex));
  };

  const addStep = (type: "manual" | "related_item") => {
    const step: IncrementValueStep =
      type === "manual"
        ? { id: newStepId(), type: "manual", text: "" }
        : { id: newStepId(), type: "related_item", nodeType: "get_answer", nodeLabel: "" };
    onChange([...steps, step]);
    setSelectedStepId(step.id);
    setAddMenuOpen(false);
  };

  const updateStep = (id: string, patch: Partial<IncrementValueStep>) => {
    onChange(steps.map((s) => (s.id === id ? ({ ...s, ...patch } as IncrementValueStep) : s)));
  };

  const removeStep = (id: string) => {
    onChange(steps.filter((s) => s.id !== id));
    if (selectedStepId === id) setSelectedStepId(null);
  };

  const hasAnyRelatedItems = relatedNodes.length > 0 || !!forEachNode;
  const relatedNodesByType = (nodeType: RelatedItemNode["nodeType"]) => relatedNodes.filter((n) => n.nodeType === nodeType);
  const selectedForEachStep =
    selectedStep && selectedStep.type === "related_item" && selectedStep.nodeType === "for_each" && forEachNode?.label === selectedStep.nodeLabel
      ? forEachNode
      : undefined;
  const selectedRelatedNode =
    selectedStep && selectedStep.type === "related_item" && selectedStep.nodeType !== "for_each"
      ? relatedNodes.find((n) => n.label === selectedStep.nodeLabel && n.nodeType === selectedStep.nodeType)
      : undefined;
  const selectedNodeIsDangling =
    selectedStep && selectedStep.type === "related_item" && !!selectedStep.nodeLabel && !selectedRelatedNode && !selectedForEachStep;

  return (
    <Dialog open={open} onOpenChange={onOpenChange} title="Increment Value" size="lg">
      <div className="flex h-[65vh] gap-4" data-testid="increment-value-dialog">
        {/* Step list */}
        <div className="flex w-72 shrink-0 flex-col gap-2 border-r border-border pr-4">
          <div className="modern-scrollbar flex-1 space-y-1.5 overflow-y-auto">
            {steps.length === 0 ? (
              <p className="rounded-lg border border-dashed border-border p-4 text-center text-xs text-muted-foreground">
                No steps yet — add one below to start building each iteration&apos;s element.
              </p>
            ) : (
              <DndContext sensors={sensors} collisionDetection={closestCenter} onDragEnd={handleDragEnd}>
                <SortableContext items={steps.map((s) => s.id)} strategy={verticalListSortingStrategy}>
                  {steps.map((step, index) => (
                    <StepListItem
                      key={step.id}
                      step={step}
                      index={index}
                      selected={step.id === selectedStepId}
                      summary={stepSummary(step, relatedNodes, forEachNode)}
                      onClick={() => setSelectedStepId(step.id)}
                      onDelete={() => removeStep(step.id)}
                    />
                  ))}
                </SortableContext>
              </DndContext>
            )}
          </div>

          <div className="relative">
            <button
              type="button"
              data-testid="increment-value-add-step"
              onClick={() => setAddMenuOpen((v) => !v)}
              className="flex w-full items-center justify-center gap-1.5 rounded-lg border border-dashed border-primary/40 py-2 text-xs font-medium text-primary transition-colors hover:border-primary hover:bg-primary/5"
            >
              <PlusIcon /> Add step
            </button>
            {addMenuOpen && (
              <div className="absolute bottom-full z-10 mb-1.5 w-full overflow-hidden rounded-lg border border-border bg-background shadow-lg">
                <button
                  type="button"
                  data-testid="increment-value-add-manual"
                  onClick={() => addStep("manual")}
                  className="block w-full px-3 py-2 text-left text-xs text-foreground hover:bg-muted"
                >
                  Manual text
                </button>
                <button
                  type="button"
                  data-testid="increment-value-add-related-item"
                  onClick={() => addStep("related_item")}
                  disabled={!hasAnyRelatedItems}
                  title={
                    hasAnyRelatedItems
                      ? undefined
                      : "No Get Answer/Execute Query/Catalog Data node nested in this same ForEach loop yet."
                  }
                  className="block w-full px-3 py-2 text-left text-xs text-foreground hover:bg-muted disabled:cursor-not-allowed disabled:opacity-40"
                >
                  Related Item
                </button>
              </div>
            )}
          </div>
        </div>

        {/* Config zone + live preview */}
        <div className="flex flex-1 flex-col gap-4 overflow-hidden">
          <div className="modern-scrollbar flex-1 overflow-y-auto">
            {!selectedStep ? (
              <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
                Select a step to configure it.
              </div>
            ) : selectedStep.type === "manual" ? (
              <div className="space-y-2" data-testid="increment-value-manual-config">
                <label className="text-xs font-medium text-muted-foreground">Manual text</label>
                <textarea
                  key={selectedStep.id}
                  autoFocus
                  rows={12}
                  value={selectedStep.text}
                  onChange={(e) => updateStep(selectedStep.id, { text: e.target.value })}
                  placeholder="Type the text for this step…"
                  className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
                />
              </div>
            ) : (
              <div className="space-y-3" data-testid="increment-value-related-item-config">
                <div className="space-y-1">
                  <label className="text-xs font-medium text-muted-foreground">Related item</label>
                  <select
                    data-testid="increment-value-node-select"
                    value={selectedStep.nodeLabel ? `${selectedStep.nodeType}:${selectedStep.nodeLabel}` : ""}
                    onChange={(e) => {
                      const separatorIndex = e.target.value.indexOf(":");
                      const nodeType = e.target.value.slice(0, separatorIndex);
                      const nodeLabel = e.target.value.slice(separatorIndex + 1);
                      updateStep(selectedStep.id, {
                        nodeType: nodeType as "get_answer" | "execute_query" | "catalog_data" | "for_each",
                        nodeLabel,
                        loopItemAttribute: undefined,
                      });
                    }}
                    className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
                  >
                    <option value="">— select an item —</option>
                    {relatedNodesByType("get_answer").length > 0 && (
                      <optgroup label="Get Answer">
                        {relatedNodesByType("get_answer").map((n) => (
                          <option key={n.id} value={`get_answer:${n.label}`}>
                            {n.label}
                          </option>
                        ))}
                      </optgroup>
                    )}
                    {relatedNodesByType("execute_query").length > 0 && (
                      <optgroup label="Execute Query">
                        {relatedNodesByType("execute_query").map((n) => (
                          <option key={n.id} value={`execute_query:${n.label}`}>
                            {n.label}
                          </option>
                        ))}
                      </optgroup>
                    )}
                    {relatedNodesByType("catalog_data").length > 0 && (
                      <optgroup label="Catalog Data">
                        {relatedNodesByType("catalog_data").map((n) => (
                          <option key={n.id} value={`catalog_data:${n.label}`}>
                            {n.label}
                          </option>
                        ))}
                      </optgroup>
                    )}
                    {forEachNode && (
                      <optgroup label="Loop">
                        <option value={`for_each:${forEachNode.label}`}>{forEachNode.label}</option>
                      </optgroup>
                    )}
                  </select>
                  {selectedNodeIsDangling && (
                    <p className="text-xs text-error" data-testid="increment-value-dangling-reference">
                      This reference is no longer available — the node may have been removed, or is no longer nested
                      in this same loop. Please reselect.
                    </p>
                  )}
                </div>
                {selectedForEachStep && (
                  <div className="space-y-1">
                    <label className="text-xs font-medium text-muted-foreground">Attribute</label>
                    <select
                      data-testid="increment-value-attribute-select"
                      value={selectedStep.loopItemAttribute ?? ""}
                      onChange={(e) => updateStep(selectedStep.id, { loopItemAttribute: e.target.value || undefined })}
                      className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
                    >
                      <option value="">— select an attribute —</option>
                      {selectedForEachStep.attributeKeys.map((attribute) => (
                        <option key={attribute} value={attribute}>
                          {attribute}
                        </option>
                      ))}
                    </select>
                    {selectedForEachStep.attributeKeys.length === 0 && (
                      <p className="text-xs text-muted-foreground">
                        This loop&apos;s items aren&apos;t a list of objects, so there are no per-item attributes to
                        select.
                      </p>
                    )}
                  </div>
                )}
                {selectedRelatedNode?.nodeType === "catalog_data" && (
                  <p className="text-xs text-muted-foreground">
                    Uses this node&apos;s whole configured content (every enabled Catalog Data group), narrowed by its
                    own Filter where configured — not a single selected group.
                  </p>
                )}
              </div>
            )}
          </div>

          <div className="shrink-0 space-y-1.5 border-t border-border pt-3">
            <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Preview (per iteration)</p>
            <div
              data-testid="increment-value-preview"
              className="modern-scrollbar max-h-32 overflow-y-auto whitespace-pre-wrap rounded-lg border border-border bg-muted/10 p-3 font-mono text-xs leading-relaxed text-foreground"
            >
              {steps.length === 0 ? (
                <span className="text-muted-foreground">Nothing to preview yet.</span>
              ) : (
                steps.map((step, index) => (
                  <span key={step.id}>
                    {index > 0 && "\n"}
                    {step.type === "manual" ? (
                      step.text || <span className="text-muted-foreground">(empty)</span>
                    ) : (
                      <span className="rounded bg-primary/10 px-1 py-0.5 text-primary">
                        ⟦ {stepSummary(step, relatedNodes, forEachNode)} ⟧
                      </span>
                    )}
                  </span>
                ))
              )}
            </div>
          </div>
        </div>
      </div>
    </Dialog>
  );
}

function StepListItem({
  step,
  index,
  selected,
  summary,
  onClick,
  onDelete,
}: {
  step: IncrementValueStep;
  index: number;
  selected: boolean;
  summary: string;
  onClick: () => void;
  onDelete: () => void;
}) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({ id: step.id });
  const style = { transform: CSS.Transform.toString(transform), transition };

  return (
    <div
      ref={setNodeRef}
      style={style}
      onClick={onClick}
      data-testid={`increment-value-step-${index}`}
      className={cn(
        "group flex cursor-pointer items-center gap-2 rounded-lg border px-2 py-2 transition-colors",
        selected ? "border-primary bg-primary/5" : "border-border hover:bg-muted/40",
        isDragging && "relative z-10 opacity-50 shadow-lg"
      )}
    >
      <span
        {...attributes}
        {...listeners}
        onClick={(e) => e.stopPropagation()}
        className="cursor-grab text-muted-foreground active:cursor-grabbing"
      >
        <GripIcon />
      </span>
      <div className="min-w-0 flex-1">
        <p className="text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">
          {index + 1}. {step.type === "manual" ? "Manual" : "Related Item"}
        </p>
        <p className="truncate text-xs text-foreground">{summary}</p>
      </div>
      <button
        type="button"
        onClick={(e) => {
          e.stopPropagation();
          onDelete();
        }}
        aria-label={`Delete step ${index + 1}`}
        className="shrink-0 text-muted-foreground opacity-0 transition-opacity hover:text-error group-hover:opacity-100"
      >
        <RemoveIcon />
      </button>
    </div>
  );
}

function GripIcon() {
  return (
    <svg viewBox="0 0 16 16" width="14" height="14" fill="currentColor" aria-hidden="true">
      <circle cx="5" cy="3" r="1.2" />
      <circle cx="11" cy="3" r="1.2" />
      <circle cx="5" cy="8" r="1.2" />
      <circle cx="11" cy="8" r="1.2" />
      <circle cx="5" cy="13" r="1.2" />
      <circle cx="11" cy="13" r="1.2" />
    </svg>
  );
}

function PlusIcon() {
  return (
    <svg width="12" height="12" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <path d="M12 5v14M5 12h14" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
    </svg>
  );
}

function RemoveIcon() {
  return (
    <svg width="12" height="12" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <path d="M3 3l10 10M13 3 3 13" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
    </svg>
  );
}
