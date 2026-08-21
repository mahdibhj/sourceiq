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
import { TOKEN_WARNING_THRESHOLD, estimateTokens, formatTokenCount } from "@/lib/utils/tokens";
import { CATALOG_DATA_GROUP_LABELS, type CatalogDataGroup, type PromptBuilderStep } from "@/types/agentsStudio";

export type ConnectedCatalogDataNode = { id: string; label: string; groups: CatalogDataGroup[] };
export type ConnectedVariableNode = { id: string; label: string };
// Filter/Chunk source nodes carry their nodeType so the picker can label the
// option group and store the correct (nodeType, label) reference.
export type ConnectedTransformNode = { id: string; label: string; nodeType: "filter_relevant_items" | "chunk_input" };
// The single ForEach this Get Answer node is nested inside, if any —
// unlike catalogNodes/variableNodes (edge-
// connected, so potentially several), there's at most one enclosing loop.
// `attributeKeys` mirrors JSON Extraction's own Attribute to Extract
// options: that ForEach's resolved Loop Items array's first sample
// element's own top-level keys.
export type ConnectedForEachNode = { id: string; label: string; attributeKeys: string[] };

function newStepId() {
  return Math.random().toString(36).slice(2, 10);
}

// The literal text an "answer_structure" step contributes to the assembled
// prompt — always derived live from the node's *current*
// config.answer_expected_structure, never a frozen snapshot, so editing that
// field elsewhere in the inspector immediately updates this step everywhere
// it's shown (step summary, live preview) without needing its own fields.
function answerStructureStepText(structure: Record<string, unknown>): string {
  return `Return your final answer strictly as JSON matching this exact structure — no extra text:\n${JSON.stringify(structure, null, 2)}`;
}

// Shared between the step-list row and the live preview so both always agree
// on what a step "means" — a node that's since been disconnected/removed
// falls through to the "no longer available" case rather than crashing.
function stepSummary(
  step: PromptBuilderStep,
  catalogNodes: ConnectedCatalogDataNode[],
  variableNodes: ConnectedVariableNode[],
  documentNodes: ConnectedVariableNode[],
  askUserNodes: ConnectedVariableNode[],
  httpToolNodes: ConnectedVariableNode[],
  transformNodes: ConnectedTransformNode[],
  forEachNode: ConnectedForEachNode | null
): string {
  if (step.type === "manual") {
    return step.text.trim() ? step.text.trim() : "(empty text)";
  }
  if (step.type === "answer_structure") {
    return "Answer Expected Structure (JSON)";
  }
  if (step.nodeType === "catalog_data") {
    const catalogNode = catalogNodes.find((n) => n.label === step.nodeLabel);
    if (catalogNode) {
      const groupLabel = step.catalogGroup ? CATALOG_DATA_GROUP_LABELS[step.catalogGroup] : "select a group";
      return `${groupLabel} · ${catalogNode.label}`;
    }
  }
  if (step.nodeType === "custom_input") {
    const variableNode = variableNodes.find((n) => n.label === step.nodeLabel);
    if (variableNode) {
      return `Content · ${variableNode.label}`;
    }
  }
  if (step.nodeType === "document") {
    const documentNode = documentNodes.find((n) => n.label === step.nodeLabel);
    if (documentNode) {
      return `Content · ${documentNode.label}`;
    }
  }
  if (step.nodeType === "ask_user") {
    const askUserNode = askUserNodes.find((n) => n.label === step.nodeLabel);
    if (askUserNode) {
      return `Answer · ${askUserNode.label}`;
    }
  }
  if (step.nodeType === "http_tool") {
    const httpToolNode = httpToolNodes.find((n) => n.label === step.nodeLabel);
    if (httpToolNode) {
      return `Response · ${httpToolNode.label}`;
    }
  }
  if (step.nodeType === "filter_relevant_items" || step.nodeType === "chunk_input") {
    const transformNode = transformNodes.find((n) => n.label === step.nodeLabel);
    if (transformNode) {
      const kindLabel = step.nodeType === "filter_relevant_items" ? "Filtered" : "Chunks";
      return `${kindLabel} · ${transformNode.label}`;
    }
  }
  if (step.nodeType === "for_each" && forEachNode && forEachNode.label === step.nodeLabel) {
    const attributeLabel = step.loopItemAttribute ?? "select an attribute";
    return `${attributeLabel} · ${forEachNode.label}`;
  }
  return "Reference no longer available";
}

// Get Answer's "Prompt Builder": an ordered,
// drag-reorderable list of steps that assemble a prompt — "Manual input"
// (free text) or "Workflow Input" (another node's data, restricted to a
// Catalog Data/Variable node *directly connected to this Get Answer node by
// an edge* — see workflow-canvas.tsx's NodeInspector for how catalogNodes/
// variableNodes are computed). Edits apply immediately via `onChange`
// (setConfigField under the hood), same as every other node config field in
// this inspector — there's no separate "save" step inside the modal itself.
export function PromptBuilderDialog({
  open,
  onOpenChange,
  steps,
  onChange,
  catalogNodes,
  variableNodes,
  documentNodes,
  askUserNodes,
  httpToolNodes,
  transformNodes,
  forEachNode = null,
  unlabeledConnectedNodeCount = 0,
  answerExpectedStructure,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  steps: PromptBuilderStep[];
  onChange: (steps: PromptBuilderStep[]) => void;
  catalogNodes: ConnectedCatalogDataNode[];
  variableNodes: ConnectedVariableNode[];
  // Document nodes connected to this Get Answer node (its own standalone
  // node type, not a Variable sub-type; see workflow-canvas.tsx's
  // connectedDocumentNodes).
  documentNodes: ConnectedVariableNode[];
  // Ask User nodes connected to this Get Answer node — a downstream prompt can reference an Ask User node's answer exactly
  // like a Variable's content (backend _resolve_workflow_input_step already
  // resolves nodeType "ask_user" to the answer text).
  askUserNodes: ConnectedVariableNode[];
  // HTTP Tool nodes connected to this Get Answer node — a downstream prompt can reference an HTTP Tool node's response body
  // exactly like a Variable's content (backend _resolve_workflow_input_step
  // resolves nodeType "http_tool" to the response body).
  httpToolNodes: ConnectedVariableNode[];
  // Filter Relevant Items / Chunk Input nodes connected to this Get Answer node
  // — a downstream prompt can reference their kept-list
  // / chunks text like a Variable (backend resolves nodeType
  // "filter_relevant_items"/"chunk_input" to that node's flattened text).
  transformNodes: ConnectedTransformNode[];
  // The ForEach this Get Answer node is nested inside, if any — a third,
  // structurally-nested (not edge-connected) source, null when not nested
  // in a loop at all.
  forEachNode?: ConnectedForEachNode | null;
  // A Workflow Input step references its source node by (type, label), not
  // id — a node connected to this Get Answer node but still carrying a
  // blank label can't be resolved reliably (a save reassigns every node's
  // id, but a label survives), so it's excluded from catalogNodes/
  // variableNodes above. Surfaced here so that exclusion isn't silent.
  unlabeledConnectedNodeCount?: number;
  answerExpectedStructure: Record<string, unknown>;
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

  const addStep = (type: "manual" | "workflow_input" | "answer_structure") => {
    const step: PromptBuilderStep =
      type === "manual"
        ? { id: newStepId(), type: "manual", text: "" }
        : type === "workflow_input"
          ? { id: newStepId(), type: "workflow_input", nodeType: "catalog_data", nodeLabel: "" }
          : { id: newStepId(), type: "answer_structure" };
    onChange([...steps, step]);
    setSelectedStepId(step.id);
    setAddMenuOpen(false);
  };

  const updateStep = (id: string, patch: Partial<PromptBuilderStep>) => {
    onChange(steps.map((s) => (s.id === id ? ({ ...s, ...patch } as PromptBuilderStep) : s)));
  };

  const removeStep = (id: string) => {
    onChange(steps.filter((s) => s.id !== id));
    if (selectedStepId === id) setSelectedStepId(null);
  };

  const hasAnyConnectedNodes =
    catalogNodes.length > 0 ||
    variableNodes.length > 0 ||
    documentNodes.length > 0 ||
    askUserNodes.length > 0 ||
    httpToolNodes.length > 0 ||
    transformNodes.length > 0 ||
    !!forEachNode;

  // Token estimate — the assembled prompt's rough token count, to
  // flag a prompt that's getting large. Manual text + Answer Structure are
  // counted exactly; a Workflow Input step contributes only its short
  // placeholder here (its real content — a Catalog Data dump, a Variable — is
  // resolved at run time), so the estimate is a *floor* when such steps exist,
  // surfaced with a note.
  const assembledPromptText = steps
    .map((step) =>
      step.type === "manual"
        ? step.text ?? ""
        : step.type === "answer_structure"
          ? answerStructureStepText(answerExpectedStructure)
          : stepSummary(step, catalogNodes, variableNodes, documentNodes, askUserNodes, httpToolNodes, transformNodes, forEachNode)
    )
    .join("\n");
  const estimatedTokens = estimateTokens(assembledPromptText);
  const hasRuntimeInputs = steps.some((s) => s.type === "workflow_input");
  const tokensAreLarge = estimatedTokens >= TOKEN_WARNING_THRESHOLD;
  const hasAnswerStructureStep = steps.some((s) => s.type === "answer_structure");
  const selectedCatalogNode =
    selectedStep && selectedStep.type === "workflow_input" && selectedStep.nodeType === "catalog_data"
      ? catalogNodes.find((n) => n.label === selectedStep.nodeLabel)
      : undefined;
  const selectedVariableNode =
    selectedStep && selectedStep.type === "workflow_input" && selectedStep.nodeType === "custom_input"
      ? variableNodes.find((n) => n.label === selectedStep.nodeLabel)
      : undefined;
  const selectedDocumentNode =
    selectedStep && selectedStep.type === "workflow_input" && selectedStep.nodeType === "document"
      ? documentNodes.find((n) => n.label === selectedStep.nodeLabel)
      : undefined;
  const selectedAskUserNode =
    selectedStep && selectedStep.type === "workflow_input" && selectedStep.nodeType === "ask_user"
      ? askUserNodes.find((n) => n.label === selectedStep.nodeLabel)
      : undefined;
  const selectedHttpToolNode =
    selectedStep && selectedStep.type === "workflow_input" && selectedStep.nodeType === "http_tool"
      ? httpToolNodes.find((n) => n.label === selectedStep.nodeLabel)
      : undefined;
  const selectedTransformNode =
    selectedStep &&
    selectedStep.type === "workflow_input" &&
    (selectedStep.nodeType === "filter_relevant_items" || selectedStep.nodeType === "chunk_input")
      ? transformNodes.find((n) => n.label === selectedStep.nodeLabel)
      : undefined;
  const selectedForEachNode =
    selectedStep && selectedStep.type === "workflow_input" && selectedStep.nodeType === "for_each" && forEachNode?.label === selectedStep.nodeLabel
      ? forEachNode
      : undefined;
  const selectedNodeIsDangling =
    selectedStep &&
    selectedStep.type === "workflow_input" &&
    selectedStep.nodeLabel &&
    !selectedCatalogNode &&
    !selectedVariableNode &&
    !selectedDocumentNode &&
    !selectedAskUserNode &&
    !selectedHttpToolNode &&
    !selectedTransformNode &&
    !selectedForEachNode;
  // A step saved before the (nodeType, nodeLabel) reference switch
  // still carries the old `nodeId` key and no `nodeLabel` at
  // all — its "Source node" select just renders unselected with no
  // explanation otherwise, since selectedNodeIsDangling only fires once a
  // nodeLabel is present. Detected via a loose runtime check since the old
  // shape no longer exists in PromptBuilderStep's type.
  const selectedStepIsLegacyFormat =
    selectedStep &&
    selectedStep.type === "workflow_input" &&
    !selectedStep.nodeLabel &&
    "nodeId" in (selectedStep as unknown as Record<string, unknown>);

  return (
    <Dialog open={open} onOpenChange={onOpenChange} title="Prompt Builder" size="lg">
      <div className="flex h-[65vh] gap-4" data-testid="prompt-builder-dialog">
        {/* Step list */}
        <div className="flex w-72 shrink-0 flex-col gap-2 border-r border-border pr-4">
          <div className="modern-scrollbar flex-1 space-y-1.5 overflow-y-auto">
            {steps.length === 0 ? (
              <p className="rounded-lg border border-dashed border-border p-4 text-center text-xs text-muted-foreground">
                No steps yet — add one below to start building this prompt.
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
                      summary={stepSummary(step, catalogNodes, variableNodes, documentNodes, askUserNodes, httpToolNodes, transformNodes, forEachNode)}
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
              data-testid="prompt-builder-add-step"
              onClick={() => setAddMenuOpen((v) => !v)}
              className="flex w-full items-center justify-center gap-1.5 rounded-lg border border-dashed border-primary/40 py-2 text-xs font-medium text-primary transition-colors hover:border-primary hover:bg-primary/5"
            >
              <PlusIcon /> Add step
            </button>
            {addMenuOpen && (
              <div className="absolute bottom-full z-10 mb-1.5 w-full overflow-hidden rounded-lg border border-border bg-background shadow-lg">
                <button
                  type="button"
                  data-testid="prompt-builder-add-manual"
                  onClick={() => addStep("manual")}
                  className="block w-full px-3 py-2 text-left text-xs text-foreground hover:bg-muted"
                >
                  Manual input
                </button>
                <button
                  type="button"
                  data-testid="prompt-builder-add-workflow-input"
                  onClick={() => addStep("workflow_input")}
                  disabled={!hasAnyConnectedNodes}
                  title={
                    hasAnyConnectedNodes
                      ? undefined
                      : unlabeledConnectedNodeCount > 0
                        ? "Connected node(s) need a Label before they can be used here — click the node on the canvas and set a Label."
                        : "Connect a Variable or Catalog Data node to this Get Answer node — or nest it inside a ForEach loop — first."
                  }
                  className="block w-full px-3 py-2 text-left text-xs text-foreground hover:bg-muted disabled:cursor-not-allowed disabled:opacity-40"
                >
                  Workflow Input
                </button>
                <button
                  type="button"
                  data-testid="prompt-builder-add-answer-structure"
                  onClick={() => addStep("answer_structure")}
                  disabled={hasAnswerStructureStep}
                  title={hasAnswerStructureStep ? "Already added — only one is needed." : undefined}
                  className="block w-full px-3 py-2 text-left text-xs text-foreground hover:bg-muted disabled:cursor-not-allowed disabled:opacity-40"
                >
                  Answer Structure
                </button>
              </div>
            )}
          </div>
          {unlabeledConnectedNodeCount > 0 && (
            <p className="rounded-lg border border-dashed border-amber-500/50 bg-amber-500/10 p-2 text-[11px] leading-snug text-amber-700 dark:text-amber-400" data-testid="prompt-builder-unlabeled-hint">
              {unlabeledConnectedNodeCount} connected node{unlabeledConnectedNodeCount === 1 ? "" : "s"} can&apos;t be
              used as a Workflow Input yet — give {unlabeledConnectedNodeCount === 1 ? "it" : "each"} a Label first
              (click the node on the canvas, set its Label field).
            </p>
          )}
        </div>

        {/* Config zone + live preview */}
        <div className="flex flex-1 flex-col gap-4 overflow-hidden">
          <div className="modern-scrollbar flex-1 overflow-y-auto">
            {!selectedStep ? (
              <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
                Select a step to configure it.
              </div>
            ) : selectedStep.type === "manual" ? (
              <div className="space-y-2" data-testid="prompt-builder-manual-config">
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
            ) : selectedStep.type === "answer_structure" ? (
              <div className="space-y-2" data-testid="prompt-builder-answer-structure-config">
                <p className="text-xs text-muted-foreground">
                  Always reflects this node&apos;s current <span className="font-medium text-foreground">Answer Expected Structure</span>{" "}
                  field below — edit that field to change what this step includes, nothing to configure here.
                </p>
                <pre className="modern-scrollbar max-h-72 overflow-auto whitespace-pre-wrap rounded-lg border border-border bg-muted/10 p-3 font-mono text-xs text-foreground">
                  {answerStructureStepText(answerExpectedStructure)}
                </pre>
              </div>
            ) : (
              <div className="space-y-3" data-testid="prompt-builder-workflow-input-config">
                <div className="space-y-1">
                  <label className="text-xs font-medium text-muted-foreground">Source node</label>
                  <select
                    data-testid="prompt-builder-node-select"
                    value={selectedStep.nodeLabel ? `${selectedStep.nodeType}:${selectedStep.nodeLabel}` : ""}
                    onChange={(e) => {
                      const separatorIndex = e.target.value.indexOf(":");
                      const nodeType = e.target.value.slice(0, separatorIndex);
                      const nodeLabel = e.target.value.slice(separatorIndex + 1);
                      updateStep(selectedStep.id, {
                        nodeType: nodeType as
                          | "catalog_data"
                          | "custom_input"
                          | "document"
                          | "ask_user"
                          | "http_tool"
                          | "filter_relevant_items"
                          | "chunk_input"
                          | "for_each",
                        nodeLabel,
                        catalogGroup: undefined,
                        loopItemAttribute: undefined,
                      });
                    }}
                    className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
                  >
                    <option value="">— select a node —</option>
                    {catalogNodes.length > 0 && (
                      <optgroup label="Catalog Data">
                        {catalogNodes.map((n) => (
                          <option key={n.id} value={`catalog_data:${n.label}`}>
                            {n.label}
                          </option>
                        ))}
                      </optgroup>
                    )}
                    {variableNodes.length > 0 && (
                      <optgroup label="Variables">
                        {variableNodes.map((n) => (
                          <option key={n.id} value={`custom_input:${n.label}`}>
                            {n.label}
                          </option>
                        ))}
                      </optgroup>
                    )}
                    {documentNodes.length > 0 && (
                      <optgroup label="Documents">
                        {documentNodes.map((n) => (
                          <option key={n.id} value={`document:${n.label}`}>
                            {n.label}
                          </option>
                        ))}
                      </optgroup>
                    )}
                    {askUserNodes.length > 0 && (
                      <optgroup label="Ask User">
                        {askUserNodes.map((n) => (
                          <option key={n.id} value={`ask_user:${n.label}`}>
                            {n.label}
                          </option>
                        ))}
                      </optgroup>
                    )}
                    {httpToolNodes.length > 0 && (
                      <optgroup label="HTTP Tool">
                        {httpToolNodes.map((n) => (
                          <option key={n.id} value={`http_tool:${n.label}`}>
                            {n.label}
                          </option>
                        ))}
                      </optgroup>
                    )}
                    {transformNodes.length > 0 && (
                      <optgroup label="Filter / Chunk">
                        {transformNodes.map((n) => (
                          <option key={n.id} value={`${n.nodeType}:${n.label}`}>
                            {n.label}
                          </option>
                        ))}
                      </optgroup>
                    )}
                    {forEachNode && (
                      <optgroup label="ForEach">
                        <option value={`for_each:${forEachNode.label}`}>{forEachNode.label}</option>
                      </optgroup>
                    )}
                  </select>
                  {selectedStepIsLegacyFormat ? (
                    <p className="text-xs text-error" data-testid="prompt-builder-legacy-reference">
                      This step was saved before node references switched from id to Label — please reselect its
                      source node below.
                    </p>
                  ) : (
                    selectedNodeIsDangling && (
                      <p className="text-xs text-error" data-testid="prompt-builder-dangling-reference">
                        This reference is no longer available — the node may have been disconnected or removed.
                        Please reselect.
                      </p>
                    )
                  )}
                </div>
                {selectedCatalogNode && (
                  <div className="space-y-1">
                    <label className="text-xs font-medium text-muted-foreground">Group</label>
                    <select
                      data-testid="prompt-builder-group-select"
                      value={selectedStep.catalogGroup ?? ""}
                      onChange={(e) =>
                        updateStep(selectedStep.id, {
                          catalogGroup: (e.target.value || undefined) as CatalogDataGroup | undefined,
                        })
                      }
                      className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
                    >
                      <option value="">— select a group —</option>
                      {selectedCatalogNode.groups.map((group) => (
                        <option key={group} value={group}>
                          {CATALOG_DATA_GROUP_LABELS[group]}
                        </option>
                      ))}
                    </select>
                    {selectedCatalogNode.groups.length === 0 && (
                      <p className="text-xs text-muted-foreground">
                        This node has no Catalog Data groups configured yet.
                      </p>
                    )}
                  </div>
                )}
                {selectedForEachNode && (
                  <div className="space-y-1">
                    <label className="text-xs font-medium text-muted-foreground">Group</label>
                    <select
                      data-testid="prompt-builder-group-select"
                      value={selectedStep.loopItemAttribute ?? ""}
                      onChange={(e) =>
                        updateStep(selectedStep.id, {
                          loopItemAttribute: e.target.value || undefined,
                        })
                      }
                      className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
                    >
                      <option value="">— select an attribute —</option>
                      {selectedForEachNode.attributeKeys.map((attribute) => (
                        <option key={attribute} value={attribute}>
                          {attribute}
                        </option>
                      ))}
                    </select>
                    {selectedForEachNode.attributeKeys.length === 0 && (
                      <p className="text-xs text-muted-foreground">
                        This loop&apos;s items aren&apos;t a list of objects, so there are no per-item attributes to
                        select.
                      </p>
                    )}
                  </div>
                )}
              </div>
            )}
          </div>

          <div className="shrink-0 space-y-1.5 border-t border-border pt-3">
            <div className="flex items-center justify-between">
              <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Preview</p>
              {steps.length > 0 && (
                <span
                  data-testid="prompt-builder-token-estimate"
                  title="Rough estimate (~4 chars/token) — flags a prompt getting large"
                  className={cn(
                    "rounded-full px-2 py-0.5 text-[11px] font-medium",
                    tokensAreLarge
                      ? "bg-warning/15 text-warning"
                      : "bg-muted text-muted-foreground"
                  )}
                >
                  ~{formatTokenCount(estimatedTokens)} tokens{hasRuntimeInputs ? "+" : ""}
                </span>
              )}
            </div>
            {tokensAreLarge && (
              <p data-testid="prompt-builder-token-warning" className="text-[11px] leading-snug text-warning">
                This prompt is large. Big prompts cost more and, past a point, make the model follow structured
                instructions less reliably — consider trimming, or filtering/chunking the data (see Filter Relevant
                Items / Chunk Input).
              </p>
            )}
            {hasRuntimeInputs && (
              <p className="text-[11px] leading-snug text-muted-foreground">
                Connected-node content (Catalog Data, Variables, …) is resolved at run time and isn&apos;t counted here —
                the real prompt will be larger.
              </p>
            )}
            <div
              data-testid="prompt-builder-preview"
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
                    ) : step.type === "answer_structure" ? (
                      answerStructureStepText(answerExpectedStructure)
                    ) : (
                      <span className="rounded bg-primary/10 px-1 py-0.5 text-primary">
                        ⟦ {stepSummary(step, catalogNodes, variableNodes, documentNodes, askUserNodes, httpToolNodes, transformNodes, forEachNode)} ⟧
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
  step: PromptBuilderStep;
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
      data-testid={`prompt-builder-step-${index}`}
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
          {index + 1}.{" "}
          {step.type === "manual" ? "Manual" : step.type === "answer_structure" ? "Answer Structure" : "Workflow Input"}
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
