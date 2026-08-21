"use client";

import {
  Background,
  Handle,
  MiniMap,
  NodeResizer,
  Panel,
  Position,
  ReactFlow,
  ReactFlowProvider,
  addEdge,
  useEdgesState,
  useNodesState,
  useReactFlow,
  useViewport,
  type Connection,
  type Edge,
  type Node,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import Link from "next/link";
import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { StatusPill } from "@/components/ui/status-pill";
import {
  useCancelRun,
  useRunTrace,
  useSaveWorkflowGraph,
  useSuggestAnswerStructure,
  useSuggestNodeConfig,
  useTestRunWorkflow,
  useValidateWorkflowGraph,
  useWorkflowGraph,
  useWorkflowRuns,
  useWorkflows,
} from "@/hooks/useAgentsStudio";
import { useDatasources } from "@/hooks/useCatalog";
import { type NodeRunState, useTestRunSocket } from "@/hooks/useTestRunSocket";
import { cn } from "@/lib/utils/cn";
import { type RelatedForEachNode, type RelatedItemNode, IncrementValueDialog } from "./increment-value-dialog";
import { type ConnectedForEachNode, PromptBuilderDialog } from "./prompt-builder-dialog";
import { SecretsPanel } from "./secrets-panel";
import { TestCasesPanel } from "./test-cases-panel";
import { VersionsPanel } from "./versions-panel";
import {
  AI_CONFIG_ASSIST_NODE_TYPES,
  ASK_USER_ANSWER_MODE_LABELS,
  ASK_USER_CHOICES_SOURCE_LABELS,
  CATALOG_DATA_GROUP_LABELS,
  CATALOG_DATA_GROUPS,
  CATALOG_FILTER_FIELDS_BY_GROUP,
  CATALOG_FILTER_OPERATOR_LABELS,
  CONTAINER_NODE_TYPES,
  CUSTOM_INPUT_TYPE_LABELS,
  EDGE_TYPE_LABELS,
  EXECUTE_QUERY_SUCCESS_CONDITION_OPERATORS,
  FOR_EACH_DEFAULT_MAX_PARALLEL_EXECUTIONS,
  FOR_EACH_HARD_MAX_PARALLEL_EXECUTIONS,
  GET_ANSWER_SUCCESS_CONDITION_OPERATORS,
  IF_CONDITION_ALLOWED_CHILD_TYPES,
  isJsonScalar,
  NODE_TYPE_LABELS,
  PALETTE_SECTIONS,
  PROMPT_TRIGGER_TYPE_LABELS,
  REPEAT_UNTIL_DEFAULT_MAX_ITERATIONS,
  REPEAT_UNTIL_HARD_MAX_ITERATIONS,
  RETRY_POLICY_DEFAULT_MAX_ATTEMPTS,
  RETRY_POLICY_HARD_MAX_ATTEMPTS,
  RETRY_POLICY_NODE_TYPES,
  SUCCESS_CONDITION_OPERATOR_LABELS,
  type AskUserAnswerMode,
  type AskUserChoicesSource,
  type CatalogDataFilter,
  type CatalogDataGroup,
  type CatalogFilterOperator,
  type CustomInputType,
  type ExtractAttributeSelection,
  type IncrementValueStep,
  type LoopItemsSelection,
  type PaletteSection,
  type PromptBuilderConfig,
  type PromptBuilderStep,
  type PromptTriggerType,
  type QueryContentSelection,
  type GraphProblem,
  type ResponseValueSelection,
  type RetryPolicyConfig,
  type TraceNode,
  type SuccessCondition,
  type SuccessConditionOperator,
  type WorkflowEdgeInput,
  type WorkflowEdgeType,
  type WorkflowGraph,
  type WorkflowNodeInput,
  type WorkflowNodeType,
  type WorkflowStatus,
} from "@/types/agentsStudio";

// Exported for the Agents Workspace "See Workflow" read-only execution view
// (workflow-execution-view.tsx), which reuses this exact node rendering
// rather than duplicating it — see AGENT_BUILDER.md's execution-view note.
export type NodeData = { nodeType: WorkflowNodeType; label: string; config: Record<string, unknown> };
export type EdgeData = { edgeType: WorkflowEdgeType };

const STATUS_TONE: Record<WorkflowStatus, "neutral" | "warning" | "success" | "info"> = {
  draft: "warning",
  active: "success",
  archived: "neutral",
  legacy: "info",
};

const DRAG_DATA_FORMAT = "application/agents-studio-node-type";
const DEFAULT_CONTAINER_WIDTH = 320;
const DEFAULT_CONTAINER_HEIGHT = 220;

// The initial config a brand-new node of this type gets, at creation time —
// not just a display fallback shown in the inspector. A prompt node's
// "Type" dropdown visually defaults to Explore Data Source, but if that
// default were only ever applied in the inspector's own render logic, a
// never-touched Prompt node's real config would stay `{}` — invisible to
// Agents Workspace's "Agent" filter (config__trigger_type=explore_data_source
// on the backend), which only matches a key that's actually present. Baking
// it in here is the same reasoning containers already follow for their own
// default width/height.
function defaultConfigForNewNode(nodeType: WorkflowNodeType, isNewContainer: boolean): Record<string, unknown> {
  if (isNewContainer) {
    const size = { width: DEFAULT_CONTAINER_WIDTH, height: DEFAULT_CONTAINER_HEIGHT };
    // repeat_until — max_iterations is *mandatory* on
    // the backend with no infinite default (the compiler refuses to build a
    // loop without one rather than inventing a number), so it's baked in at
    // creation time like Prompt's trigger_type, never left as a display-only
    // fallback the real config wouldn't actually carry.
    if (nodeType === "repeat_until") return { ...size, max_iterations: REPEAT_UNTIL_DEFAULT_MAX_ITERATIONS };
    return size;
  }
  if (nodeType === "prompt") return { trigger_type: "explore_data_source" };
  if (nodeType === "get_answer") {
    return { prompt_builder: { steps: [{ id: "answer-structure-default", type: "answer_structure" }] } };
  }
  // ask_user — a Prompt Builder for the question
  // (no answer_structure step: it's asked to a person, not the LLM), free
  // text by default.
  if (nodeType === "ask_user") {
    return { prompt_builder: { steps: [] }, answer_mode: "free_text" };
  }
  return {};
}
const MIN_CONTAINER_WIDTH = 220;
const MIN_CONTAINER_HEIGHT = 140;
// Fallback dimensions for a NodeCard that hasn't been measured by xyflow yet
// (w-52 = 208px; height is an estimate for its two lines of text + padding).
// Once rendered, node.measured.width/height (set by xyflow's own
// ResizeObserver) is used instead — this is only a first-paint fallback.
const NODE_CARD_WIDTH = 208;
const NODE_CARD_HEIGHT = 64;
// Margin left around a container's children when auto-growing it to fit them.
const CONTAINER_FIT_PADDING = 24;
// A child that's itself a loop/container gets triple the margin (user-
// directed) — nested loops read more clearly with noticeably more breathing
// room than a plain action/input child needs.
const NESTED_CONTAINER_FIT_PADDING = CONTAINER_FIT_PADDING * 3;

// Every CONTAINER_NODE_TYPES entry except `group` requires a confirm before
// nesting something inside it — `group` is a plain visual/organizational container
// with no execution semantics, so dragging/dropping into one keeps nesting
// immediately, exactly as before.
const LOOP_CONFIRM_NODE_TYPES = new Set<WorkflowNodeType>(["for_each", "if_condition", "repeat_until"]);

function isContainer(node: Node<NodeData>) {
  return CONTAINER_NODE_TYPES.has(node.data.nodeType);
}

// An if_condition may only ever hold a single child, and only a Get Answer
// or Execute Query action (mirrored server-side in
// WorkflowGraphSaveSerializer.validate). Returns null when the nest is
// allowed, or a human-readable reason it isn't — shown in the "Place
// inside...?" dialog in place of the usual confirm question.
function ifConditionBlockReason(
  nds: Node<NodeData>[],
  containerId: string,
  incomingNodeType: WorkflowNodeType
): string | null {
  if (!IF_CONDITION_ALLOWED_CHILD_TYPES.has(incomingNodeType)) {
    return "An If node can only contain a Get Answer or Execute Query action.";
  }
  if (nds.some((n) => n.parentId === containerId)) {
    return "This If node already contains an action — remove it first.";
  }
  return null;
}

function containerSize(data: NodeData): { width: number; height: number } {
  return {
    width: typeof data.config.width === "number" ? data.config.width : DEFAULT_CONTAINER_WIDTH,
    height: typeof data.config.height === "number" ? data.config.height : DEFAULT_CONTAINER_HEIGHT,
  };
}

// How many ancestors up the parent chain a node sits — used to prefer the
// most deeply nested candidate when a drag target overlaps several nested
// containers at once (every nested box also overlaps all its ancestors'
// larger boxes), and to process auto-grow innermost-first.
function depthOf(node: Node<NodeData>, byId: Map<string, Node<NodeData>>): number {
  let depth = 0;
  let current = node;
  while (current.parentId) {
    const parent = byId.get(current.parentId);
    if (!parent) break;
    depth++;
    current = parent;
  }
  return depth;
}

// xyflow requires a parent node to appear before its children in the nodes
// array, however deep the nesting goes (containers can now nest inside
// containers — see onNodeDragStop) — a recursive insert (parent chain first,
// then the node itself) handles any depth, not just one level.
function sortForRendering(nds: Node<NodeData>[]): Node<NodeData>[] {
  const byId = new Map(nds.map((n) => [n.id, n]));
  const result: Node<NodeData>[] = [];
  const added = new Set<string>();
  const addNode = (n: Node<NodeData>) => {
    if (added.has(n.id)) return;
    if (n.parentId) {
      const parent = byId.get(n.parentId);
      if (parent) addNode(parent);
    }
    added.add(n.id);
    result.push(n);
  };
  nds.forEach(addNode);
  return result;
}

// Recurses up the full parent chain — needed now that a container can itself
// be nested inside another container, not just one level deep.
function toAbsolutePosition(node: Node<NodeData>, allNodes: Node<NodeData>[]): { x: number; y: number } {
  if (!node.parentId) return node.position;
  const parent = allNodes.find((n) => n.id === node.parentId);
  if (!parent) return node.position;
  const parentAbsolute = toAbsolutePosition(parent, allNodes);
  return { x: node.position.x + parentAbsolute.x, y: node.position.y + parentAbsolute.y };
}

// True if `candidateId` sits anywhere in `nodeId`'s current parent chain —
// used to refuse a reparent that would make a node its own ancestor (e.g.
// dragging a container onto a container nested inside it).
// Mirrored server-side by dag.py's own `is_descendant_of` — keep
// the two in sync if either changes. The `seen` guard matches it: a parent
// chain that loops back on itself would otherwise spin forever.
function isDescendantOf(candidateId: string, nodeId: string, nds: Node<NodeData>[]): boolean {
  const seen = new Set<string>();
  let current = nds.find((n) => n.id === candidateId);
  while (current?.parentId && !seen.has(current.parentId)) {
    if (current.parentId === nodeId) return true;
    seen.add(current.parentId);
    current = nds.find((n) => n.id === current!.parentId);
  }
  return false;
}

// A repeat_until's **back-edge** — the one cycle a
// graph is allowed to contain. TypeScript mirror of `dag.py`'s own
// `repeat_until_back_edges`: an edge qualifies only when its target is a
// `repeat_until` node and its source is nested inside *that same*
// repeat_until (through any number of Groups — `isDescendantOf` walks the
// whole parent chain, exactly as the backend's own `is_descendant_of` does).
// Keep the two in sync if either changes, same posture as
// catalogFilter.ts/catalog_filter.py. Used to decide whether "Loop body" is
// even offerable as an edge type, so the mistake surfaces at wire-time
// instead of only as a save rejection.
function isRepeatUntilBackEdge(edge: Edge<EdgeData>, nds: Node<NodeData>[]): boolean {
  const target = nds.find((n) => n.id === edge.target);
  if (target?.data.nodeType !== "repeat_until") return false;
  return isDescendantOf(edge.source, edge.target, nds);
}

// The body node a repeat_until's condition is evaluated against — the source
// of its back-edge ("run the body; check the tail answer; met → exit, else →
// repeat"). The backend requires that node to be a Get Answer, for the same
// reason if_condition restricts its own evaluable child: a Get Answer's
// response_value is the only thing the engine can evaluate a condition
// against.
function findRepeatUntilTailNode(
  repeatUntilNode: Node<NodeData>,
  nds: Node<NodeData>[],
  eds: Edge<EdgeData>[]
): Node<NodeData> | null {
  const backEdge = eds.find(
    (e) => e.target === repeatUntilNode.id && (e.data?.edgeType ?? "default") === "loop_body" && isRepeatUntilBackEdge(e, nds)
  );
  if (!backEdge) return null;
  return nds.find((n) => n.id === backEdge.source) ?? null;
}

// ForEach's "Loop Items" node — the Get Answer
// node whose Answer Expected Structure "feeds" a given ForEach: either a Get
// Answer node with an edge pointing directly at it, or — failing that — an
// If node with an edge pointing at it whose own nested child is a Get
// Answer node (mirrors a real workflow shape: If -> condition_true ->
// ForEach, Get Answer nested inside the If). Any edge type qualifies, same
// as every other "structurally adjacent" rule in this file (e.g. Prompt
// Builder's connected-node rule doesn't filter by edge type either).
// Exported for the Agents Workspace execution view (workflow-execution-view.tsx),
// which reuses this exact resolution to fetch the same Get Answer node's
// real, executed answer that the Studio-side Loop Items dropdown builds its
// options from — see AGENT_BUILDER.md's execution-view note.
export function findLoopItemsSourceNode(
  forEachNode: Node<NodeData>,
  nds: Node<NodeData>[],
  eds: Edge<EdgeData>[]
): Node<NodeData> | null {
  const incomingSourceIds = new Set(eds.filter((e) => e.target === forEachNode.id).map((e) => e.source));
  const incomingSources = nds.filter((n) => incomingSourceIds.has(n.id));
  const directGetAnswer = incomingSources.find((n) => n.data.nodeType === "get_answer");
  if (directGetAnswer) return directGetAnswer;
  const viaIfCondition = incomingSources.find((n) => n.data.nodeType === "if_condition");
  if (viaIfCondition) {
    const child = nds.find((n) => n.parentId === viaIfCondition.id);
    if (child?.data.nodeType === "get_answer") return child;
  }
  return null;
}

// The nearest ForEach ancestor of a node, walking up through any number of
// intervening `group` containers — a plain Group has zero execution meaning
// of its own (purely a visual/organizational container, per
// CONTAINER_NODE_TYPES's own comment), so a node nested inside one or more
// Groups that are themselves nested inside a ForEach still counts as
// "inside" that ForEach for JSON Extraction's purposes (not just the
// *direct* parent). Stops and returns null the moment it hits anything else (a
// top-level node, or a non-Group/non-ForEach container like an If, which a
// json_extraction can't be nested in anyway per IF_CONDITION_ALLOWED_CHILD_TYPES).
// Exported for the execution view, which needs the identical walk to decide
// both click-eligibility and which ForEach's resolved items to read from.
export function findEnclosingForEach(node: Node<NodeData>, nds: Node<NodeData>[]): Node<NodeData> | null {
  let current = node.parentId ? nds.find((n) => n.id === node.parentId) : undefined;
  while (current) {
    if (current.data.nodeType === "for_each") return current;
    if (current.data.nodeType !== "group") return null;
    current = current.parentId ? nds.find((n) => n.id === current!.parentId) : undefined;
  }
  return null;
}

// Catalog Data's "Filter" needs the JSON
// Extraction node it's directly connected to by an edge (any type, either
// direction — symmetric, unlike findLoopItemsSourceNode's "edge pointing
// at it" rule, since neither node is specifically the other's
// source/target here). A node with several qualifying edges just uses the
// first JSON Extraction found — same "first match wins" posture as
// findLoopItemsSourceNode. Exported for the execution view, which reuses
// this exact resolution to find the same node the Studio dropdown reads
// its Attribute to Extract from.
export function findConnectedJsonExtraction(
  node: Node<NodeData>,
  nds: Node<NodeData>[],
  eds: Edge<EdgeData>[]
): Node<NodeData> | null {
  const connectedIds = new Set(
    eds.filter((e) => e.source === node.id || e.target === node.id).map((e) => (e.source === node.id ? e.target : e.source))
  );
  return nds.find((n) => connectedIds.has(n.id) && n.data.nodeType === "json_extraction") ?? null;
}

// Top-level keys of a JSON object whose sample value is an array — any
// element type, including arrays of objects (e.g. Answer Expected
// Structure's "queries": [{"q": "", "rel_tables": []}]) — used by ForEach's
// "Loop Items" dropdown.
function arrayTypedKeys(structure: Record<string, unknown>): string[] {
  return Object.entries(structure)
    .filter(([, value]) => Array.isArray(value))
    .map(([key]) => key);
}

// The top-level keys of a Loop Items array's *first sample element* — used
// by JSON Extraction's "Attribute to Extract" dropdown. Empty for a scalar array (e.g. an array of strings) or an
// empty array — there's nothing meaningful to pick an "attribute" of.
// Exported for the execution view, which re-derives the same set to keep
// its own resolution logic consistent with what the Studio dropdown offered.
export function loopItemAttributeKeys(loopArraySample: unknown[]): string[] {
  const first = loopArraySample[0];
  if (first === null || typeof first !== "object" || Array.isArray(first)) return [];
  return Object.keys(first as Record<string, unknown>);
}

// Grows (never shrinks) each container just enough to contain its direct
// children, deepest containers first so a nested container's own grown size
// is accounted for before its parent's fit is computed. This is what makes
// "drop a second action in, or nest another loop inside" visibly make the
// box bigger instead of letting content overflow its border.
function fitContainerSizes(nds: Node<NodeData>[]): Node<NodeData>[] {
  const byId = new Map(nds.map((n) => [n.id, n]));
  const next = new Map(nds.map((n) => [n.id, n]));
  const containersDeepestFirst = nds.filter(isContainer).sort((a, b) => depthOf(b, byId) - depthOf(a, byId));

  for (const container of containersDeepestFirst) {
    const children = nds.filter((n) => n.parentId === container.id);
    if (children.length === 0) continue;

    let maxX = 0;
    let maxY = 0;
    for (const child of children) {
      const current = next.get(child.id) ?? child;
      const childIsContainer = isContainer(current);
      const size = childIsContainer
        ? containerSize(current.data)
        : { width: current.measured?.width ?? NODE_CARD_WIDTH, height: current.measured?.height ?? NODE_CARD_HEIGHT };
      const padding = childIsContainer ? NESTED_CONTAINER_FIT_PADDING : CONTAINER_FIT_PADDING;
      maxX = Math.max(maxX, current.position.x + size.width + padding);
      maxY = Math.max(maxY, current.position.y + size.height + padding);
    }

    const currentContainer = next.get(container.id) ?? container;
    const currentSize = containerSize(currentContainer.data);
    const neededWidth = Math.max(currentSize.width, maxX);
    const neededHeight = Math.max(currentSize.height, maxY);
    if (neededWidth !== currentSize.width || neededHeight !== currentSize.height) {
      next.set(container.id, {
        ...currentContainer,
        data: {
          ...currentContainer.data,
          config: { ...currentContainer.data.config, width: neededWidth, height: neededHeight },
        },
      });
    }
  }

  return nds.map((n) => next.get(n.id) ?? n);
}

export function graphToFlow(graph: WorkflowGraph): { nodes: Node<NodeData>[]; edges: Edge<EdgeData>[] } {
  const nodes: Node<NodeData>[] = graph.nodes.map((n) => ({
    id: String(n.id),
    type: CONTAINER_NODE_TYPES.has(n.node_type) ? "containerNode" : "nodeCard",
    position: { x: n.position_x, y: n.position_y },
    ...(n.parent_node ? { parentId: String(n.parent_node), extent: "parent" as const } : {}),
    data: { nodeType: n.node_type, label: n.label, config: n.config },
  }));
  const edges: Edge<EdgeData>[] = graph.edges.map((e) => ({
    id: String(e.id),
    source: String(e.source_node),
    target: String(e.target_node),
    label: EDGE_TYPE_LABELS[e.edge_type],
    data: { edgeType: e.edge_type },
  }));
  return { nodes: sortForRendering(nodes), edges };
}

// Live node illumination during a Test Run — a node's label → its
// run state, provided by WorkflowCanvasInner from the test-run socket. Module-
// scope so NodeCard/ContainerNode (stable module-scope components) can read it,
// same pattern as ResizeContainerContext.
const RunStateContext = createContext<Record<string, NodeRunState>>({});

function runStateRing(state: NodeRunState | undefined): string {
  if (state === "running") return "!border-primary ring-2 ring-primary/40 animate-pulse";
  if (state === "completed") return "!border-success ring-1 ring-success/40";
  if (state === "failed") return "!border-error ring-2 ring-error/40";
  return "";
}

function NodeCard({ data, selected }: { data: NodeData; selected?: boolean }) {
  const customSubtype =
    data.nodeType === "custom_input" && typeof data.config.input_type === "string"
      ? CUSTOM_INPUT_TYPE_LABELS[data.config.input_type as CustomInputType]
      : null;
  const runState = useContext(RunStateContext)[data.label];
  return (
    <div
      data-testid={`node-${data.nodeType}`}
      className={cn(
        "w-52 rounded-lg border-2 bg-background p-2.5 shadow-sm",
        selected ? "border-primary" : "border-border",
        runStateRing(runState)
      )}
    >
      <Handle type="target" position={Position.Left} />
      <Handle type="source" position={Position.Right} />
      <p className="truncate text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
        {NODE_TYPE_LABELS[data.nodeType]}
        {customSubtype && ` · ${customSubtype}`}
      </p>
      <p className="truncate text-sm font-medium text-foreground">{data.label || NODE_TYPE_LABELS[data.nodeType]}</p>
    </div>
  );
}

// Commits a manual resize-drag's final size into that node's config (the
// same width/height slot auto-grow and the config-JSON textarea both use)
// and re-runs fitContainerSizes, so growing a nested container by hand also
// grows its own ancestor(s) if that now makes it stick out of them. Provided
// by WorkflowCanvasInner — ContainerNode is defined at module scope for a
// stable component reference across renders, so it reaches this via context
// rather than a prop threaded through node `data` (which would otherwise
// need to be kept in sync on every node update, and can't safely hold a
// function anyway since node data round-trips through the save payload).
const ResizeContainerContext = createContext<(id: string, width: number, height: number) => void>(() => {});

// Resizable container/regrouping-zone form —
// shared by group/for_each/if_condition/repeat_until. group has zero
// execution meaning and gets no handles; the other three are real control-flow
// steps drawn as a box instead of a small card, so they keep connection
// handles like any other node — a repeat_until especially needs them, since
// its own body-entry, exit and back-edge all attach here. Sized from
// config.width/height —
// grown automatically (fitContainerSizes) or dragged by hand via the
// NodeResizer handles, both writing to the same two fields the config-JSON
// textarea also edits, so all three ways of changing size stay consistent.
function ContainerNode({ id, data, selected }: { id: string; data: NodeData; selected?: boolean }) {
  const resizeContainer = useContext(ResizeContainerContext);
  const runState = useContext(RunStateContext)[data.label];
  const { width, height } = containerSize(data);
  return (
    <div
      data-testid={`node-${data.nodeType}`}
      style={{ width, height }}
      className={cn(
        "rounded-xl border-2 border-dashed bg-muted/10 transition-colors",
        selected ? "border-primary" : "border-border",
        runStateRing(runState)
      )}
    >
      <NodeResizer
        isVisible={!!selected}
        minWidth={MIN_CONTAINER_WIDTH}
        minHeight={MIN_CONTAINER_HEIGHT}
        lineClassName="!border-primary/50"
        handleClassName="!h-2.5 !w-2.5 !rounded-full !border-2 !border-background !bg-primary !shadow-sm"
        onResizeEnd={(_event, params) => resizeContainer(id, params.width, params.height)}
      />
      {data.nodeType !== "group" && (
        <>
          <Handle type="target" position={Position.Left} />
          <Handle type="source" position={Position.Right} />
        </>
      )}
      <p className="truncate px-2 pt-1.5 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
        {data.label || NODE_TYPE_LABELS[data.nodeType]}
      </p>
    </div>
  );
}

export const nodeTypes = { nodeCard: NodeCard, containerNode: ContainerNode };

export function WorkflowCanvas({
  workflowId,
  projectId,
  orgSlug,
}: {
  workflowId: number;
  projectId: number;
  orgSlug: string;
}) {
  const listHref = `/orgs/${orgSlug}/projects/${projectId}/agents-studio`;
  const { data: graph, isLoading, error } = useWorkflowGraph(workflowId);

  if (isLoading) return <p className="p-4 text-sm text-muted-foreground">Loading…</p>;
  if (error || !graph) {
    return <p className="p-4 text-sm text-error">{error instanceof Error ? error.message : "Workflow not found."}</p>;
  }

  return (
    <ReactFlowProvider>
      <WorkflowCanvasInner workflowId={workflowId} projectId={projectId} listHref={listHref} initialGraph={graph} />
    </ReactFlowProvider>
  );
}

function WorkflowCanvasInner({
  workflowId,
  projectId,
  listHref,
  initialGraph,
}: {
  workflowId: number;
  projectId: number;
  listHref: string;
  initialGraph: WorkflowGraph;
}) {
  const saveGraph = useSaveWorkflowGraph(workflowId);
  const { screenToFlowPosition, deleteElements, getIntersectingNodes, setCenter } = useReactFlow<Node<NodeData>>();

  const [nodes, setNodes, onNodesChange] = useNodesState<Node<NodeData>>([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge<EdgeData>>([]);
  // Name/status are read-only on this canvas (renaming is a list-page
  // action, see agents-studio-explorer.tsx) — plain values, not state, since
  // nothing on this page ever changes them.
  const name = initialGraph.name;
  const workflowStatus = initialGraph.status;
  const generatedObjective = initialGraph.is_agent_generated ? initialGraph.generated_from_objective : null;
  const [dirty, setDirty] = useState(false);
  const [selected, setSelected] = useState<{ kind: "node" | "edge"; id: string } | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const nextClientId = useRef(0);
  const wrapperRef = useRef<HTMLDivElement>(null);

  // Fullscreen. Wraps the header
  // *and* the canvas+aside row (not just the canvas) so the node inspector
  // stays visible in fullscreen instead of disappearing along with the rest
  // of the app chrome.
  const fullscreenContainerRef = useRef<HTMLDivElement>(null);
  const [isFullscreen, setIsFullscreen] = useState(false);

  // The Fullscreen API can also be exited by the browser itself (Escape key,
  // browser chrome button) without going through our own toggle — listening
  // for the event, rather than only setting state in the click handler, is
  // what keeps `isFullscreen` truthful in both directions.
  useEffect(() => {
    const onFullscreenChange = () => setIsFullscreen(document.fullscreenElement === fullscreenContainerRef.current);
    document.addEventListener("fullscreenchange", onFullscreenChange);
    return () => document.removeEventListener("fullscreenchange", onFullscreenChange);
  }, []);

  const toggleFullscreen = () => {
    if (document.fullscreenElement) {
      document.exitFullscreen?.();
    } else {
      fullscreenContainerRef.current?.requestFullscreen?.();
    }
  };

  // Snapshot of an existing node's position/parent right before a drag
  // starts — lets a cancelled nest-into-loop confirmation put it back
  // exactly where it was, not just "somewhere unparented".
  const dragStartRef = useRef<Map<string, Pick<Node<NodeData>, "position" | "parentId" | "extent">>>(new Map());
  // "Place inside this loop?" confirmation (for_each/if_condition
  // only — LOOP_CONFIRM_NODE_TYPES). Two shapes:
  // "move" is an already-placed node being dragged onto a loop's box;
  // "create" is a brand-new node dropped straight from the palette onto one
  // (which, unlike every other container, doesn't nest immediately even
  // though dragging an existing node onto one does). `blockedReason`, when
  // set, means the nest isn't allowed at all (if_condition's single-child,
  // Get Answer/Execute Query-only restriction) — the dialog then only offers
  // to close/revert, never to confirm.
  const [pendingReparent, setPendingReparent] = useState<
    | {
        kind: "move";
        nodeId: string;
        parentId: string;
        containerLabel: string;
        revert: Pick<Node<NodeData>, "position" | "parentId" | "extent">;
        blockedReason?: string;
      }
    | {
        kind: "create";
        nodeType: WorkflowNodeType;
        position: { x: number; y: number };
        parentId: string;
        containerLabel: string;
        blockedReason?: string;
      }
    | null
  >(null);

  // Seeds the canvas exactly once from the server — deliberately not an
  // effect that re-runs whenever the query's cached data object changes
  // (as a read-only diagram could): this canvas holds
  // real in-progress edits, and a stray background refetch replacing that
  // state out from under the user would be a correctness bug here, not just
  // a harmless re-render. A successful Save explicitly rebuilds from the
  // response instead (see handleSave below), which is the only other time
  // server data should ever overwrite local state.
  useEffect(() => {
    const flow = graphToFlow(initialGraph);
    setNodes(flow.nodes);
    setEdges(flow.edges);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const markDirty = () => setDirty(true);

  const handleNodesChange: typeof onNodesChange = (changes) => {
    // A container's children don't cascade-delete with it (xyflow doesn't do
    // this automatically for parentId nesting) — un-parent them first so
    // they survive as top-level nodes at their current on-screen position,
    // rather than being left pointing at a parent that no longer exists.
    const removedContainerIds = new Set(
      changes
        .filter((c) => c.type === "remove")
        .map((c) => c.id)
        .filter((id) => {
          const node = nodes.find((n) => n.id === id);
          return node && isContainer(node);
        })
    );
    if (removedContainerIds.size > 0) {
      setNodes((nds) =>
        nds.map((n) => {
          if (!n.parentId || !removedContainerIds.has(n.parentId)) return n;
          // Drop parentId/extent on purpose: the node is being un-parented.
          const { parentId: _parentId, extent: _extent, ...rest } = n;
          return { ...rest, position: toAbsolutePosition(n, nds) };
        })
      );
    }
    onNodesChange(changes);
    if (changes.some((c) => c.type !== "select" && c.type !== "dimensions")) markDirty();
    if (changes.some((c) => c.type === "remove" && selected?.kind === "node" && c.id === selected.id)) {
      setSelected(null);
    }
  };

  const handleEdgesChange: typeof onEdgesChange = (changes) => {
    onEdgesChange(changes);
    if (changes.some((c) => c.type !== "select")) markDirty();
    if (changes.some((c) => c.type === "remove" && selected?.kind === "edge" && c.id === selected.id)) {
      setSelected(null);
    }
  };

  // Manual resize (NodeResizer) commits straight to config, same slot
  // auto-grow uses, then re-runs the fit pass so a by-hand enlargement of a
  // nested container can grow its own ancestor(s) too.
  const resizeContainer = (id: string, width: number, height: number) => {
    setNodes((nds) =>
      fitContainerSizes(
        nds.map((n) => (n.id === id ? { ...n, data: { ...n.data, config: { ...n.data.config, width, height } } } : n))
      )
    );
    markDirty();
  };

  // Captures where a node was, right before it's dragged, so a cancelled
  // nest-into-loop confirmation (below) can put it back exactly there.
  const onNodeDragStart = (_event: MouseEvent | TouchEvent, node: Node<NodeData>) => {
    dragStartRef.current.set(node.id, { position: node.position, parentId: node.parentId, extent: node.extent });
  };

  // Drag-to-nest: dropping/moving a node so it overlaps a container
  // (group/for_each/if_condition) reparents it into that container (position
  // converted to be relative to it); dragging it back out clears the parent
  // and converts back to an absolute position. Containers can nest
  // inside other containers too — guarded
  // against creating a cycle (dragging a container onto one of its own
  // descendants) via isDescendantOf. **Entering a for_each/if_condition
  // (not group) asks for confirmation first** — nothing is committed until the user answers; see
  // pendingReparent/confirmPendingReparent/cancelPendingReparent below.
  const onNodeDragStop = (_event: MouseEvent | TouchEvent, draggedNode: Node<NodeData>) => {
    let committed = false;
    setNodes((nds) => {
      const current = nds.find((n) => n.id === draggedNode.id);
      if (!current) return nds;
      const byId = new Map(nds.map((n) => [n.id, n]));
      const candidates = getIntersectingNodes(draggedNode).filter(
        (n) => n.id !== current.id && isContainer(n) && !isDescendantOf(n.id, current.id, nds)
      );
      // Prefer the most deeply nested match: a node dropped inside an inner
      // loop's box necessarily also overlaps every ancestor loop's (larger)
      // box, so taking whichever candidate comes first would cap nesting at
      // one level instead of landing in the innermost one the user meant.
      const overlappingGroup = candidates.reduce<Node<NodeData> | undefined>(
        (deepest, candidate) => (!deepest || depthOf(candidate, byId) > depthOf(deepest, byId) ? candidate : deepest),
        undefined
      );
      const newParentId = overlappingGroup?.id ?? null;
      if ((current.parentId ?? null) === newParentId) return nds;

      if (overlappingGroup && LOOP_CONFIRM_NODE_TYPES.has(overlappingGroup.data.nodeType)) {
        const snapshot = dragStartRef.current.get(current.id) ?? {
          position: current.position,
          parentId: current.parentId,
          extent: current.extent,
        };
        const blockedReason =
          overlappingGroup.data.nodeType === "if_condition"
            ? ifConditionBlockReason(nds, overlappingGroup.id, current.data.nodeType) ?? undefined
            : undefined;
        setPendingReparent({
          kind: "move",
          nodeId: current.id,
          parentId: overlappingGroup.id,
          containerLabel: NODE_TYPE_LABELS[overlappingGroup.data.nodeType],
          revert: snapshot,
          blockedReason,
        });
        // Left exactly as xyflow's own live-drag already positioned it —
        // still visually wherever the user dropped it, not yet reparented.
        return nds;
      }

      committed = true;
      const absolutePosition = toAbsolutePosition(current, nds);
      let updated: Node<NodeData>;
      if (newParentId) {
        const parent = nds.find((n) => n.id === newParentId)!;
        const parentAbsolute = toAbsolutePosition(parent, nds);
        updated = {
          ...current,
          parentId: newParentId,
          extent: "parent",
          position: { x: absolutePosition.x - parentAbsolute.x, y: absolutePosition.y - parentAbsolute.y },
        };
      } else {
        // Drop parentId/extent on purpose: the node is leaving its group.
        const { parentId: _parentId, extent: _extent, ...rest } = current;
        updated = { ...rest, position: absolutePosition };
      }
      return fitContainerSizes(sortForRendering(nds.map((n) => (n.id === draggedNode.id ? updated : n))));
    });
    if (committed) markDirty();
  };

  // Confirmed half of the for_each/if_condition nest confirmation above —
  // applies the exact same reparent (kind: "move") or creates the new node
  // already nested (kind: "create", see handleDrop below) that was held back
  // pending the user's answer.
  const confirmPendingReparent = () => {
    if (!pendingReparent || pendingReparent.blockedReason) return;
    if (pendingReparent.kind === "move") {
      const { nodeId, parentId } = pendingReparent;
      setNodes((nds) => {
        const current = nds.find((n) => n.id === nodeId);
        const parent = nds.find((n) => n.id === parentId);
        if (!current || !parent) return nds;
        const absolutePosition = toAbsolutePosition(current, nds);
        const parentAbsolute = toAbsolutePosition(parent, nds);
        const updated: Node<NodeData> = {
          ...current,
          parentId,
          extent: "parent",
          position: { x: absolutePosition.x - parentAbsolute.x, y: absolutePosition.y - parentAbsolute.y },
        };
        return fitContainerSizes(sortForRendering(nds.map((n) => (n.id === nodeId ? updated : n))));
      });
    } else {
      const { nodeType, position, parentId } = pendingReparent;
      const isNewContainer = CONTAINER_NODE_TYPES.has(nodeType);
      const id = `new-node-${nextClientId.current++}`;
      const config = defaultConfigForNewNode(nodeType, isNewContainer);
      setNodes((nds) => {
        const parent = nds.find((n) => n.id === parentId);
        if (!parent) return nds;
        const parentAbsolute = toAbsolutePosition(parent, nds);
        const newNode: Node<NodeData> = {
          id,
          type: isNewContainer ? "containerNode" : "nodeCard",
          position: { x: position.x - parentAbsolute.x, y: position.y - parentAbsolute.y },
          parentId,
          extent: "parent",
          data: { nodeType, label: "", config },
        };
        return fitContainerSizes(sortForRendering(nds.concat(newNode)));
      });
    }
    markDirty();
    setPendingReparent(null);
  };

  // Cancelled half — a "move" snaps back to its exact pre-drag position/
  // parent (a true no-op, not "unparented wherever it was dropped"); a
  // "create" simply never happened — the node was never added, nothing to
  // revert.
  const cancelPendingReparent = () => {
    if (pendingReparent?.kind === "move") {
      const { nodeId, revert } = pendingReparent;
      setNodes((nds) =>
        nds.map((n) => {
          if (n.id !== nodeId) return n;
          if (revert.parentId) {
            return { ...n, position: revert.position, parentId: revert.parentId, extent: revert.extent };
          }
          // Drop parentId/extent on purpose: the node had no parent before.
          const { parentId: _parentId, extent: _extent, ...rest } = n;
          return { ...rest, position: revert.position };
        })
      );
    }
    setPendingReparent(null);
  };

  const onConnect = (connection: Connection) => {
    if (!connection.source || !connection.target || connection.source === connection.target) return;
    const alreadyExists = edges.some(
      (e) => e.source === connection.source && e.target === connection.target && e.data?.edgeType === "default"
    );
    if (alreadyExists) return;
    const id = `new-edge-${nextClientId.current++}`;
    setEdges((eds) =>
      addEdge({ ...connection, id, label: EDGE_TYPE_LABELS.default, data: { edgeType: "default" } as EdgeData }, eds)
    );
    markDirty();
  };

  const handleDrop = (event: React.DragEvent) => {
    event.preventDefault();
    const nodeType = event.dataTransfer.getData(DRAG_DATA_FORMAT) as WorkflowNodeType | "";
    if (!nodeType) return;
    // Defense-in-depth backstop for the palette's own disabled state
    // (NodePalette) — only one Prompt trigger is allowed per workflow.
    if (nodeType === "prompt" && nodes.some((n) => n.data.nodeType === "prompt")) return;
    const position = screenToFlowPosition({ x: event.clientX, y: event.clientY });
    const isNewContainer = CONTAINER_NODE_TYPES.has(nodeType);

    // A fresh palette drop has never auto-nested into anything (unlike
    // dragging an already-placed node onto a container) — that stays true
    // for `group`. Landing on a for_each/if_condition's box is the one special
    // case: it nests too, but only after
    // confirmation, same as the reposition case above.
    const width = isNewContainer ? DEFAULT_CONTAINER_WIDTH : NODE_CARD_WIDTH;
    const height = isNewContainer ? DEFAULT_CONTAINER_HEIGHT : NODE_CARD_HEIGHT;
    const byId = new Map(nodes.map((n) => [n.id, n]));
    const candidates = getIntersectingNodes({ x: position.x, y: position.y, width, height }, true).filter(
      (n) => isContainer(n) && LOOP_CONFIRM_NODE_TYPES.has(n.data.nodeType)
    );
    const overlappingGroup = candidates.reduce<Node<NodeData> | undefined>(
      (deepest, candidate) => (!deepest || depthOf(candidate, byId) > depthOf(deepest, byId) ? candidate : deepest),
      undefined
    );

    if (overlappingGroup) {
      const blockedReason =
        overlappingGroup.data.nodeType === "if_condition"
          ? ifConditionBlockReason(nodes, overlappingGroup.id, nodeType) ?? undefined
          : undefined;
      setPendingReparent({
        kind: "create",
        nodeType,
        position,
        parentId: overlappingGroup.id,
        containerLabel: NODE_TYPE_LABELS[overlappingGroup.data.nodeType],
        blockedReason,
      });
      return;
    }

    const id = `new-node-${nextClientId.current++}`;
    const config = defaultConfigForNewNode(nodeType, isNewContainer);
    setNodes((nds) =>
      sortForRendering(
        nds.concat({
          id,
          type: isNewContainer ? "containerNode" : "nodeCard",
          position,
          data: { nodeType, label: "", config },
        })
      )
    );
    markDirty();
  };

  const selectedNode = selected?.kind === "node" ? (nodes.find((n) => n.id === selected.id) ?? null) : null;
  const selectedEdge = selected?.kind === "edge" ? (edges.find((e) => e.id === selected.id) ?? null) : null;

  const updateSelectedNode = (patch: Partial<NodeData>) => {
    if (!selectedNode) return;
    setNodes((nds) => nds.map((n) => (n.id === selectedNode.id ? { ...n, data: { ...n.data, ...patch } } : n)));
    markDirty();
  };

  const updateSelectedEdgeType = (edgeType: WorkflowEdgeType) => {
    if (!selectedEdge) return;
    setEdges((eds) =>
      eds.map((e) =>
        e.id === selectedEdge.id ? { ...e, label: EDGE_TYPE_LABELS[edgeType], data: { edgeType } } : e
      )
    );
    markDirty();
  };

  // The save/validate payload, built the same way for both so live validation
  // sees exactly what a save would persist.
  const buildGraphInput = useCallback(() => {
    const nodeInputs: WorkflowNodeInput[] = nodes.map((n) => ({
      client_id: n.id,
      node_type: n.data.nodeType,
      label: n.data.label,
      config: n.data.config,
      position_x: n.position.x,
      position_y: n.position.y,
      parent_client_id: n.parentId ?? null,
    }));
    const edgeInputs: WorkflowEdgeInput[] = edges.map((e) => ({
      source_client_id: e.source,
      target_client_id: e.target,
      edge_type: e.data?.edgeType ?? "default",
    }));
    return { nodes: nodeInputs, edges: edgeInputs };
  }, [nodes, edges]);

  // Live graph validation — debounced on every graph change. Warn-
  // only: these never block Save, they surface in the problems panel so a
  // "won't run yet: X" is visible before wasting a run. Best-effort — a failed
  // validate call (offline, etc.) simply leaves the last result in place.
  const validateGraph = useValidateWorkflowGraph(workflowId);
  const [problems, setProblems] = useState<GraphProblem[]>([]);
  const [problemsPanelOpen, setProblemsPanelOpen] = useState(false);
  const validateMutate = validateGraph.mutateAsync;
  useEffect(() => {
    const timer = setTimeout(() => {
      validateMutate(buildGraphInput())
        .then(setProblems)
        .catch(() => {});
    }, 500);
    return () => clearTimeout(timer);
  }, [buildGraphInput, validateMutate]);

  // Center + select a node on the canvas (by react-flow id, or by label — the
  // trace refers to nodes by label).
  const focusNode = (node: Node<NodeData> | undefined) => {
    if (!node) return;
    setSelected({ kind: "node", id: node.id });
    const abs = toAbsolutePosition(node, nodes);
    const w = node.measured?.width ?? NODE_CARD_WIDTH;
    const h = node.measured?.height ?? NODE_CARD_HEIGHT;
    setCenter(abs.x + w / 2, abs.y + h / 2, { zoom: 1.2, duration: 400 });
  };
  const focusProblemNode = (clientId: string | null) => {
    if (clientId) focusNode(nodes.find((n) => n.id === clientId));
  };
  const focusNodeByLabel = (label: string) => {
    if (label) focusNode(nodes.find((n) => n.data.label === label));
  };

  const handleSave = async () => {
    setSaveError(null);
    try {
      const saved = await saveGraph.mutateAsync(buildGraphInput());
      const flow = graphToFlow(saved);
      setNodes(flow.nodes);
      setEdges(flow.edges);
      setSelected(null);
      setDirty(false);
    } catch (e) {
      setSaveError(e instanceof Error ? e.message : "Failed to save workflow graph.");
    }
  };

  // --- Test Run — run the saved graph on a sample input, watch
  // nodes light up live, then read the per-node trace. ------------------------
  const datasources = useDatasources(projectId);
  const testRun = useTestRunWorkflow(workflowId);
  const [testPanelOpen, setTestPanelOpen] = useState(false);
  const [testInput, setTestInput] = useState("");
  const [testDatasourceId, setTestDatasourceId] = useState<number | null>(null);
  const [testSessionId, setTestSessionId] = useState<number | null>(null);
  const [runNonce, setRunNonce] = useState(0);
  const { nodeStates, runId, runStatus } = useTestRunSocket(testSessionId, runNonce);
  // The trace is fetched once the run finishes (the socket knows its run id).
  const traceRunId = runStatus === "completed" || runStatus === "failed" ? runId : null;
  const trace = useRunTrace(workflowId, traceRunId);

  const startTestRun = async () => {
    if (!testInput.trim() || testDatasourceId === null) return;
    setRunNonce((n) => n + 1);
    try {
      const res = await testRun.mutateAsync({ input: testInput.trim(), datasource_id: testDatasourceId });
      setTestSessionId(res.session_id);
    } catch {
      // surfaced via testRun.error below
    }
  };

  // --- Observability — recent runs of this agent + drill-down to
  // a run's trace. -----------------------------------------------------------
  const [runsPanelOpen, setRunsPanelOpen] = useState(false);
  const [selectedRunId, setSelectedRunId] = useState<number | null>(null);
  const runsList = useWorkflowRuns(workflowId, runsPanelOpen);
  const cancelRun = useCancelRun(workflowId);
  const selectedTrace = useRunTrace(workflowId, selectedRunId);
  const [testsPanelOpen, setTestsPanelOpen] = useState(false);
  const [versionsPanelOpen, setVersionsPanelOpen] = useState(false);
  const [secretsPanelOpen, setSecretsPanelOpen] = useState(false);

  return (
    <div
      ref={fullscreenContainerRef}
      className={cn("flex flex-col gap-3", isFullscreen ? "h-screen bg-background p-3" : "h-full")}
    >
      <div className="flex items-center justify-between">
        <div>
          <Link href={listHref} className="text-xs text-muted-foreground hover:underline">
            ← Agents Studio
          </Link>
          <div className="flex items-center gap-2">
            <h1 className="text-lg font-semibold text-foreground">{name}</h1>
            <StatusPill tone={STATUS_TONE[workflowStatus]}>{workflowStatus}</StatusPill>
          </div>
        </div>
        <div className="relative flex items-center gap-2">
          {dirty && !saveGraph.isPending && <span className="text-xs text-muted-foreground">Unsaved changes</span>}
          {saveError && <span className="text-xs text-error">{saveError}</span>}
          <button
            type="button"
            data-testid="test-run-button"
            onClick={() => setTestPanelOpen((v) => !v)}
            className="flex items-center gap-1.5 rounded-lg border border-border px-2.5 py-1.5 text-xs font-medium text-foreground transition-colors hover:bg-muted"
          >
            ▶ Test
          </button>
          <button
            type="button"
            data-testid="runs-button"
            onClick={() => {
              setRunsPanelOpen((v) => !v);
              setSelectedRunId(null);
            }}
            className="flex items-center gap-1.5 rounded-lg border border-border px-2.5 py-1.5 text-xs font-medium text-foreground transition-colors hover:bg-muted"
          >
            Runs
          </button>
          <button
            type="button"
            data-testid="tests-button"
            onClick={() => setTestsPanelOpen((v) => !v)}
            className="flex items-center gap-1.5 rounded-lg border border-border px-2.5 py-1.5 text-xs font-medium text-foreground transition-colors hover:bg-muted"
          >
            Tests
          </button>
          <button
            type="button"
            data-testid="versions-button"
            onClick={() => setVersionsPanelOpen((v) => !v)}
            className="flex items-center gap-1.5 rounded-lg border border-border px-2.5 py-1.5 text-xs font-medium text-foreground transition-colors hover:bg-muted"
          >
            Versions
          </button>
          <button
            type="button"
            data-testid="secrets-button"
            onClick={() => setSecretsPanelOpen((v) => !v)}
            className="flex items-center gap-1.5 rounded-lg border border-border px-2.5 py-1.5 text-xs font-medium text-foreground transition-colors hover:bg-muted"
          >
            Secrets
          </button>
          {testsPanelOpen && (
            <div className="absolute right-0 top-full z-20 mt-2 w-[26rem] rounded-lg border border-border bg-background p-3 shadow-xl">
              <TestCasesPanel workflowId={workflowId} projectId={projectId} />
            </div>
          )}
          {versionsPanelOpen && (
            <div
              data-testid="versions-panel"
              className="absolute right-0 top-full z-20 mt-2 w-[26rem] rounded-lg border border-border bg-background p-3 shadow-xl"
            >
              <VersionsPanel workflowId={workflowId} />
            </div>
          )}
          {secretsPanelOpen && (
            <div
              data-testid="secrets-panel"
              className="absolute right-0 top-full z-20 mt-2 w-[26rem] rounded-lg border border-border bg-background p-3 shadow-xl"
            >
              <SecretsPanel projectId={projectId} />
            </div>
          )}
          {runsPanelOpen && (
            <div
              data-testid="runs-panel"
              className="absolute right-0 top-full z-20 mt-2 w-[26rem] space-y-2 rounded-lg border border-border bg-background p-3 shadow-xl"
            >
              <div className="flex items-center justify-between">
                <p className="text-xs font-semibold text-foreground">Recent runs</p>
                {runsList.data && (
                  <p className="text-[11px] text-muted-foreground">
                    {runsList.data.summary.total ?? 0} total · {runsList.data.summary.completed ?? 0} ok ·{" "}
                    {runsList.data.summary.failed ?? 0} failed
                  </p>
                )}
              </div>
              {runsList.data?.spend && selectedRunId === null && (
                <p data-testid="runs-spend" className="text-[11px] text-muted-foreground">
                  <span className="font-medium text-foreground">Spend</span> · {runsList.data.spend.llm_calls} LLM
                  calls · {(runsList.data.spend.total_tokens / 1000).toFixed(1)}k tokens · ~$
                  {runsList.data.spend.estimated_cost_usd.toFixed(4)}{" "}
                  <span className="opacity-70">(estimate)</span>
                </p>
              )}
              {selectedRunId !== null ? (
                <div className="space-y-1.5">
                  <button
                    type="button"
                    onClick={() => setSelectedRunId(null)}
                    className="text-[11px] text-primary hover:underline"
                  >
                    ← Back to runs
                  </button>
                  {selectedTrace.data ? (
                    <RunTracePanel nodes={selectedTrace.data.nodes} onLocateLabel={focusNodeByLabel} />
                  ) : (
                    <p className="text-[11px] text-muted-foreground">Loading trace…</p>
                  )}
                </div>
              ) : (runsList.data?.runs.length ?? 0) === 0 ? (
                <p className="text-[11px] text-muted-foreground">
                  {runsList.isLoading ? "Loading…" : "No runs yet — use Test, or send this agent a message."}
                </p>
              ) : (
                <ul className="modern-scrollbar max-h-72 space-y-1 overflow-y-auto">
                  {runsList.data?.runs.map((run) => (
                    <li key={run.id} className="flex items-stretch gap-1">
                      <button
                        type="button"
                        data-testid="runs-row"
                        onClick={() => setSelectedRunId(run.id)}
                        className="flex min-w-0 flex-1 items-center gap-2 rounded-md border border-border px-2 py-1.5 text-left text-[11px] hover:bg-muted"
                      >
                        <span
                          className={cn(
                            "h-1.5 w-1.5 shrink-0 rounded-full",
                            run.status === "failed"
                              ? "bg-error"
                              : run.status === "completed"
                                ? "bg-success"
                                : run.status === "paused"
                                  ? "bg-warning"
                                  : run.status === "cancelled"
                                    ? "bg-muted-foreground"
                                    : "bg-primary animate-pulse"
                          )}
                        />
                        <span className="min-w-0 flex-1 truncate text-foreground">
                          #{run.id} · {run.status}
                          {run.is_test && <span className="text-muted-foreground"> · test</span>}
                        </span>
                        <span className="shrink-0 text-muted-foreground">
                          {run.node_count} nodes{run.duration_seconds !== null ? ` · ${run.duration_seconds}s` : ""}
                          {run.total_tokens > 0 ? ` · ~$${run.estimated_cost_usd.toFixed(4)}` : ""}
                        </span>
                      </button>
                      {run.status === "paused" && (
                        <button
                          type="button"
                          data-testid="run-cancel"
                          title="Cancel this paused run"
                          onClick={() => cancelRun.mutate(run.id)}
                          disabled={cancelRun.isPending}
                          className="shrink-0 rounded-md border border-border px-2 text-[11px] font-medium text-error hover:bg-muted disabled:opacity-50"
                        >
                          Cancel
                        </button>
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
          {testPanelOpen && (
            <div
              data-testid="test-run-panel"
              className="absolute right-0 top-full z-20 mt-2 w-[26rem] space-y-2 rounded-lg border border-border bg-background p-3 shadow-xl"
            >
              <p className="text-xs font-semibold text-foreground">Test this agent</p>
              <p className="text-[11px] text-muted-foreground">
                Runs the <span className="font-medium">saved</span> graph on a sample input. Save first if you&apos;ve
                edited.
              </p>
              <textarea
                data-testid="test-run-input"
                rows={3}
                value={testInput}
                onChange={(e) => setTestInput(e.target.value)}
                placeholder="A sample user prompt to run the agent with…"
                className="w-full rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
              />
              <select
                data-testid="test-run-datasource"
                value={testDatasourceId ?? ""}
                onChange={(e) => setTestDatasourceId(e.target.value ? Number(e.target.value) : null)}
                className="w-full rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
              >
                <option value="">— pick a data source —</option>
                {(datasources.data ?? []).map((ds) => (
                  <option key={ds.id} value={ds.id}>
                    {ds.name}
                  </option>
                ))}
              </select>
              <div className="flex items-center justify-between">
                <span className="text-[11px] text-muted-foreground">
                  {runStatus === "running"
                    ? "Running…"
                    : runStatus === "completed"
                      ? "Done — see the trace below"
                      : runStatus === "failed"
                        ? "Run failed — see the trace"
                        : ""}
                </span>
                <Button
                  data-testid="test-run-start"
                  onClick={startTestRun}
                  disabled={!testInput.trim() || testDatasourceId === null || testRun.isPending || runStatus === "running"}
                >
                  {testRun.isPending || runStatus === "running" ? "Running…" : "Run"}
                </Button>
              </div>
              {testRun.error && <p className="text-[11px] text-error">{String(testRun.error)}</p>}
              {trace.data && <RunTracePanel nodes={trace.data.nodes} onLocateLabel={focusNodeByLabel} />}
            </div>
          )}
          {problems.length > 0 && (
            <button
              type="button"
              data-testid="graph-problems-chip"
              onClick={() => setProblemsPanelOpen((v) => !v)}
              className="flex items-center gap-1.5 rounded-full border border-warning/40 bg-warning/10 px-2.5 py-1 text-xs font-medium text-warning transition-colors hover:bg-warning/20"
            >
              <WarningIcon />
              {problems.length} issue{problems.length === 1 ? "" : "s"}
            </button>
          )}
          <Button onClick={handleSave} disabled={!dirty || saveGraph.isPending}>
            {saveGraph.isPending ? "Saving…" : "Save"}
          </Button>
          {problemsPanelOpen && problems.length > 0 && (
            <div
              data-testid="graph-problems-panel"
              className="absolute right-0 top-full z-20 mt-2 w-96 overflow-hidden rounded-lg border border-border bg-background shadow-xl"
            >
              <div className="flex items-center justify-between border-b border-border bg-warning/5 px-3 py-2">
                <p className="text-xs font-semibold text-foreground">This graph won&apos;t run yet</p>
                <button
                  type="button"
                  onClick={() => setProblemsPanelOpen(false)}
                  className="text-xs text-muted-foreground hover:text-foreground"
                >
                  Close
                </button>
              </div>
              <ul className="modern-scrollbar max-h-72 divide-y divide-border overflow-y-auto">
                {problems.map((p, i) => (
                  <li key={`${p.code}-${i}`}>
                    <button
                      type="button"
                      data-testid="graph-problem-row"
                      onClick={() => {
                        focusProblemNode(p.node_client_id);
                        setProblemsPanelOpen(false);
                      }}
                      disabled={!p.node_client_id}
                      className="block w-full px-3 py-2 text-left text-xs text-foreground transition-colors hover:bg-muted disabled:cursor-default"
                    >
                      {p.message}
                      {p.node_client_id && <span className="mt-0.5 block text-[10px] text-primary">Click to locate</span>}
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      </div>

      {generatedObjective && (
        <div
          data-testid="agent-generated-banner"
          className="rounded-lg border border-primary/30 bg-primary/5 px-3 py-2 text-xs text-foreground"
        >
          <span className="font-medium text-primary">Generated draft</span> — planned from your objective:{" "}
          <span className="italic">“{generatedObjective}”</span>. Review, edit and run it like any other agent.
        </div>
      )}

      <div className="flex flex-1 gap-3">
        <div
          ref={wrapperRef}
          data-testid="agents-studio-canvas"
          className={cn("flex-1 rounded-lg border border-border", isFullscreen ? "h-full" : "h-[72vh]")}
          onDragOver={(e) => e.preventDefault()}
          onDrop={handleDrop}
        >
          <ResizeContainerContext.Provider value={resizeContainer}>
           <RunStateContext.Provider value={nodeStates}>
            <ReactFlow
              nodes={nodes}
              edges={edges}
              nodeTypes={nodeTypes}
              onNodesChange={handleNodesChange}
              onEdgesChange={handleEdgesChange}
              onConnect={onConnect}
              onNodeDragStart={onNodeDragStart}
              onNodeDragStop={onNodeDragStop}
              onNodeClick={(_, node) => setSelected({ kind: "node", id: node.id })}
              onEdgeClick={(_, edge) => setSelected({ kind: "edge", id: edge.id })}
              onPaneClick={() => setSelected(null)}
              deleteKeyCode={["Backspace", "Delete"]}
              fitView
              minZoom={0.2}
              proOptions={{ hideAttribution: true }}
            >
              <Background />
              <Panel position="bottom-left">
                <ZoomControls isFullscreen={isFullscreen} onToggleFullscreen={toggleFullscreen} />
              </Panel>
              <MiniMap
                pannable
                zoomable
                className="!rounded-lg !border !border-white/10 !shadow-lg"
                bgColor="#0f172a"
                maskColor="rgba(15, 23, 42, 0.75)"
                maskStrokeColor="#38bdf8"
                maskStrokeWidth={1.5}
                nodeColor="#38bdf8"
                nodeStrokeColor="#0ea5e9"
                nodeStrokeWidth={1}
                nodeBorderRadius={4}
              />
              <Panel position="top-left">
                <NodePalette hasPromptNode={nodes.some((n) => n.data.nodeType === "prompt")} />
              </Panel>
            </ReactFlow>
           </RunStateContext.Provider>
          </ResizeContainerContext.Provider>
        </div>

        <aside
          className={cn(
            "w-72 shrink-0 overflow-y-auto rounded-lg border border-border p-3",
            isFullscreen ? "h-full" : "h-[72vh]"
          )}
        >
          {selectedNode ? (
            <NodeInspector
              node={selectedNode}
              workflowId={workflowId}
              projectId={projectId}
              childNode={nodes.find((n) => n.parentId === selectedNode.id) ?? null}
              nodes={nodes}
              edges={edges}
              onChange={updateSelectedNode}
              onDelete={() => {
                deleteElements({ nodes: [{ id: selectedNode.id }] });
                setSelected(null);
                markDirty();
              }}
            />
          ) : selectedEdge ? (
            <EdgeInspector
              edge={selectedEdge}
              sourceIsIfCondition={nodes.find((n) => n.id === selectedEdge.source)?.data.nodeType === "if_condition"}
              isBackEdgeShape={isRepeatUntilBackEdge(selectedEdge, nodes)}
              onChangeType={updateSelectedEdgeType}
              onDelete={() => {
                deleteElements({ edges: [{ id: selectedEdge.id }] });
                setSelected(null);
                markDirty();
              }}
            />
          ) : (
            <p className="text-sm text-muted-foreground">
              Drag a node from the palette onto the canvas, or click an existing node or edge to edit it. No node
              type executes anything yet — that&apos;s a later build step.
            </p>
          )}
        </aside>
      </div>

      <Dialog
        open={pendingReparent !== null}
        onOpenChange={(open) => {
          if (!open) cancelPendingReparent();
        }}
        title={
          pendingReparent
            ? pendingReparent.blockedReason
              ? `Can't place inside ${pendingReparent.containerLabel}`
              : `Place inside ${pendingReparent.containerLabel}?`
            : ""
        }
      >
        <div data-testid="reparent-confirm-panel" className="space-y-3 text-sm">
          <p className="text-sm text-foreground">
            {pendingReparent?.blockedReason
              ? pendingReparent.blockedReason
              : pendingReparent?.kind === "create"
                ? `This new node will be nested inside this ${pendingReparent.containerLabel} — its position will be relative to it.`
                : `This node will be nested inside this ${pendingReparent?.containerLabel} — its position will become relative to it.`}
          </p>
          <div className="flex justify-end gap-2 pt-2">
            {pendingReparent?.blockedReason ? (
              <Button data-testid="reparent-cancel" onClick={cancelPendingReparent}>
                Close
              </Button>
            ) : (
              <>
                <Button data-testid="reparent-cancel" variant="secondary" onClick={cancelPendingReparent}>
                  Cancel
                </Button>
                <Button data-testid="reparent-confirm" onClick={confirmPendingReparent}>
                  Place inside
                </Button>
              </>
            )}
          </div>
        </div>
      </Dialog>
    </div>
  );
}

// Replaces xyflow's default `<Controls>` (plain white square buttons) with a
// rounded/border/blur card matching the app's other floating panels, instead
// of looking like unstyled library defaults. `useReactFlow`/`useViewport` work
// here because this renders as a child of `<ReactFlow>`, which provides
// their context.
function ZoomControls({
  isFullscreen,
  onToggleFullscreen,
}: {
  isFullscreen: boolean;
  onToggleFullscreen: () => void;
}) {
  const { zoomIn, zoomOut, fitView } = useReactFlow();
  const { zoom } = useViewport();
  // Skips the very first run — only an actual fullscreen *toggle* should
  // re-fit. Without this guard the effect also fires on mount (isFullscreen
  // starts false, but the dependency array still satisfies on mount),
  // re-fitting moments after <ReactFlow fitView>'s own initial fit and
  // shifting every node's position out from under anything that already
  // measured them (e.g. a test computing a handle's coordinates right after
  // load).
  const hasMountedRef = useRef(false);

  // The canvas resizes on entering/exiting fullscreen; xyflow's own
  // ResizeObserver picks up the new size, but the viewport stays wherever it
  // was — re-fitting is what makes the toggle actually feel like "show the
  // whole graph", not just "make the box bigger".
  useEffect(() => {
    if (!hasMountedRef.current) {
      hasMountedRef.current = true;
      return;
    }
    const frame = requestAnimationFrame(() => fitView({ duration: 200 }));
    return () => cancelAnimationFrame(frame);
  }, [isFullscreen, fitView]);

  return (
    <div className="flex items-center gap-0.5 rounded-lg border border-border bg-background/90 p-1 shadow-sm backdrop-blur">
      <ZoomControlButton label="Zoom out" onClick={() => zoomOut({ duration: 150 })}>
        <MinusIcon />
      </ZoomControlButton>
      <span className="min-w-[3.5ch] px-1 text-center text-xs tabular-nums text-muted-foreground">
        {Math.round(zoom * 100)}%
      </span>
      <ZoomControlButton label="Zoom in" onClick={() => zoomIn({ duration: 150 })}>
        <PlusIcon />
      </ZoomControlButton>
      <div className="mx-1 h-4 w-px bg-border" />
      <ZoomControlButton label={isFullscreen ? "Exit fullscreen" : "Fill screen"} onClick={onToggleFullscreen}>
        {isFullscreen ? <CompressIcon /> : <ExpandIcon />}
      </ZoomControlButton>
    </div>
  );
}

function ZoomControlButton({
  label,
  onClick,
  children,
}: {
  label: string;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      onClick={onClick}
      className="flex h-7 w-7 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-primary"
    >
      {children}
    </button>
  );
}

function PlusIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <path d="M8 3v10M3 8h10" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
    </svg>
  );
}

// The Test Run trace — one row per node execution (per ForEach
// iteration too), expandable to its real prompt/answer/query/result/error.
function RunTracePanel({ nodes, onLocateLabel }: { nodes: TraceNode[]; onLocateLabel: (label: string) => void }) {
  const [openIndex, setOpenIndex] = useState<number | null>(null);
  const dot = (status: string) =>
    status === "failed" ? "bg-error" : status === "running" ? "bg-primary animate-pulse" : "bg-success";
  const preview = (v: unknown) => {
    if (v === undefined || v === null) return "";
    const s = typeof v === "string" ? v : JSON.stringify(v, null, 2);
    return s.length > 2000 ? `${s.slice(0, 2000)}\n… (${s.length - 2000} more chars)` : s;
  };
  return (
    <div data-testid="test-run-trace" className="mt-1 space-y-1 border-t border-border pt-2">
      <p className="text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">Trace</p>
      <ul className="modern-scrollbar max-h-72 space-y-1 overflow-y-auto">
        {nodes.map((n, i) => (
          <li key={i} className="rounded-md border border-border">
            <button
              type="button"
              data-testid="trace-row"
              onClick={() => setOpenIndex(openIndex === i ? null : i)}
              className="flex w-full items-center gap-2 px-2 py-1.5 text-left text-[11px] hover:bg-muted"
            >
              <span className={cn("h-1.5 w-1.5 shrink-0 rounded-full", dot(n.status))} />
              <span className="min-w-0 flex-1 truncate text-foreground">
                {n.node_label || n.node_type}
                {n.loop_index !== null && <span className="text-muted-foreground"> · #{n.loop_index}</span>}
              </span>
              <span className="shrink-0 text-muted-foreground">{n.node_type}</span>
            </button>
            {openIndex === i && (
              <div className="space-y-1.5 border-t border-border px-2 py-1.5">
                {n.node_label && (
                  <button
                    type="button"
                    onClick={() => onLocateLabel(n.node_label)}
                    className="text-[10px] text-primary hover:underline"
                  >
                    Locate on canvas
                  </button>
                )}
                {n.error && <p className="whitespace-pre-wrap text-[10px] text-error">{n.error}</p>}
                {[
                  ["Prompt", n.prompt],
                  ["Answer", n.answer],
                  ["Query", n.query],
                  ["Result", n.result],
                ]
                  .filter(([, v]) => v !== undefined && v !== "" && v !== null)
                  .map(([label, v]) => (
                    <div key={label as string}>
                      <p className="text-[10px] font-semibold text-muted-foreground">{label as string}</p>
                      <pre className="modern-scrollbar max-h-32 overflow-auto whitespace-pre-wrap rounded bg-muted/30 p-1.5 font-mono text-[10px] text-foreground">
                        {preview(v)}
                      </pre>
                    </div>
                  ))}
              </div>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

function WarningIcon() {
  return (
    <svg width="13" height="13" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <path d="M8 1.5 15 14H1L8 1.5Z" stroke="currentColor" strokeWidth="1.3" strokeLinejoin="round" />
      <path d="M8 6v3.5" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" />
      <circle cx="8" cy="11.6" r="0.7" fill="currentColor" />
    </svg>
  );
}

function MinusIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <path d="M3 8h10" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
    </svg>
  );
}

function ExpandIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <path
        d="M2 6V2H6M10 2H14V6M14 10V14H10M6 14H2V10"
        stroke="currentColor"
        strokeWidth="1.3"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

function CompressIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <path
        d="M5 2V5H2M11 2V5H14M14 11H11V14M2 11H5V14"
        stroke="currentColor"
        strokeWidth="1.3"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

function NodePalette({ hasPromptNode }: { hasPromptNode: boolean }) {
  const [collapsed, setCollapsed] = useState<Set<PaletteSection>>(new Set());

  const toggleSection = (section: PaletteSection) => {
    setCollapsed((prev) => {
      const next = new Set(prev);
      if (next.has(section)) next.delete(section);
      else next.add(section);
      return next;
    });
  };

  return (
    // Capped well short of the canvas's own 72vh height (not just under it)
    // so this top-left panel can never grow tall enough to overlap the
    // bottom-left zoom controls — both are separate xyflow Panels, not
    // something the library keeps clear of each other automatically.
    <div className="modern-scrollbar max-h-[45vh] w-52 overflow-y-auto rounded-lg border border-border bg-background/95 p-2 shadow-sm backdrop-blur">
      <p className="px-1 pb-1 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
        Drag onto canvas
      </p>
      {PALETTE_SECTIONS.map((section) => {
        const isCollapsed = collapsed.has(section.title);
        return (
          <div key={section.title} className="mb-1">
            <button
              type="button"
              data-testid={`palette-section-${section.title}`}
              onClick={() => toggleSection(section.title)}
              aria-expanded={!isCollapsed}
              className="flex w-full items-center justify-between rounded-md px-1.5 py-1 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground hover:bg-muted"
            >
              {section.title}
              <span aria-hidden="true">{isCollapsed ? "▸" : "▾"}</span>
            </button>
            {!isCollapsed && (
              <div className="space-y-1 py-1 pl-0.5">
                {section.nodeTypes.map((nodeType) => {
                  // Only one Prompt trigger is allowed per workflow
                  // (also enforced server-side in
                  // WorkflowGraphSaveSerializer.validate). Disabling the
                  // palette entry once one already exists on the canvas
                  // prevents the situation outright, rather than reacting to
                  // a drop that already happened.
                  const disabled = nodeType === "prompt" && hasPromptNode;
                  return (
                    <div
                      key={nodeType}
                      data-testid={`palette-${nodeType}`}
                      draggable={!disabled}
                      aria-disabled={disabled}
                      title={disabled ? "Only one Prompt trigger is allowed per workflow" : undefined}
                      onDragStart={
                        disabled
                          ? undefined
                          : (e) => {
                              e.dataTransfer.setData(DRAG_DATA_FORMAT, nodeType);
                              e.dataTransfer.effectAllowed = "move";
                            }
                      }
                      className={cn(
                        "rounded-md border border-border bg-background px-2 py-1.5 text-xs font-medium",
                        disabled
                          ? "cursor-not-allowed text-muted-foreground opacity-50"
                          : "cursor-grab text-foreground active:cursor-grabbing"
                      )}
                    >
                      {NODE_TYPE_LABELS[nodeType]}
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}

function NodeInspector({
  node,
  workflowId,
  projectId,
  childNode,
  nodes,
  edges,
  onChange,
  onDelete,
}: {
  node: Node<NodeData>;
  workflowId: number;
  projectId: number;
  childNode: Node<NodeData> | null;
  nodes: Node<NodeData>[];
  edges: Edge<EdgeData>[];
  onChange: (patch: Partial<NodeData>) => void;
  onDelete: () => void;
}) {
  const [configText, setConfigText] = useState(() => JSON.stringify(node.data.config, null, 2));
  const [configError, setConfigError] = useState<string | null>(null);
  const [aiAssistOpen, setAiAssistOpen] = useState(false);
  // Get Answer's "Answer Expected Structure" — its
  // own JSON textarea, separate from the generic Config (JSON) one below,
  // same local-text-then-apply-on-blur pattern as configText/applyConfig.
  const [answerStructureText, setAnswerStructureText] = useState(() =>
    JSON.stringify(node.data.config.answer_expected_structure ?? {}, null, 2)
  );
  const [answerStructureError, setAnswerStructureError] = useState<string | null>(null);
  // Get Answer's own "chat with AI" — separate from the generic Config
  // (JSON) one below, scoped to just this field instead of the whole config.
  const [structureAiAssistOpen, setStructureAiAssistOpen] = useState(false);
  // Execute Query's "Query Content" — Manual
  // mode's free-text SQL, same local-text-then-apply-on-blur pattern as
  // answerStructureText/applyAnswerStructure above (plain text, not JSON, so
  // no parse step on commit).
  const [queryContentText, setQueryContentText] = useState(() => {
    const initial = node.data.config.query_content as Partial<QueryContentSelection> | undefined;
    return initial?.source === "manual" ? (initial.text ?? "") : "";
  });
  // HTTP Tool's Headers — edited as a JSON object in
  // its own textarea, same local-text-then-parse-on-blur pattern as the
  // Answer Expected Structure above (an invalid object is just not applied).
  const [httpHeadersText, setHttpHeadersText] = useState(() => {
    const headers = node.data.config.headers;
    return headers && typeof headers === "object" ? JSON.stringify(headers, null, 2) : "";
  });
  const [httpHeadersError, setHttpHeadersError] = useState<string | null>(null);
  // Filter Relevant Items keywords — edited as a
  // comma-separated string, committed to config.keywords (array) on blur, same
  // local-text-then-apply pattern as the headers textarea above.
  const [filterKeywordsText, setFilterKeywordsText] = useState(() =>
    Array.isArray(node.data.config.keywords) ? (node.data.config.keywords as string[]).join(", ") : ""
  );

  useEffect(() => {
    setConfigText(JSON.stringify(node.data.config, null, 2));
    setConfigError(null);
    setAiAssistOpen(false);
    setAnswerStructureText(JSON.stringify(node.data.config.answer_expected_structure ?? {}, null, 2));
    setAnswerStructureError(null);
    setStructureAiAssistOpen(false);
    const queryContent = node.data.config.query_content as Partial<QueryContentSelection> | undefined;
    setQueryContentText(queryContent?.source === "manual" ? (queryContent.text ?? "") : "");
    const headers = node.data.config.headers;
    setHttpHeadersText(headers && typeof headers === "object" ? JSON.stringify(headers, null, 2) : "");
    setHttpHeadersError(null);
    setFilterKeywordsText(
      Array.isArray(node.data.config.keywords) ? (node.data.config.keywords as string[]).join(", ") : ""
    );
    // Only reset local text when a *different* node is selected — re-running
    // on every keystroke's own resulting node-data change would fight typing.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [node.id]);

  const applyConfig = () => {
    try {
      const parsed = configText.trim() === "" ? {} : JSON.parse(configText);
      onChange({ config: parsed });
      setConfigError(null);
    } catch {
      setConfigError("Invalid JSON — not applied.");
    }
  };

  // Used by the Custom-input sub-type select below — keeps the raw JSON
  // textarea in sync immediately rather than waiting for its next blur.
  const setConfigField = (key: string, value: unknown) => {
    const merged = { ...node.data.config, [key]: value };
    setConfigText(JSON.stringify(merged, null, 2));
    setConfigError(null);
    onChange({ config: merged });
  };

  // Sets several config keys atomically — needed when one change implies
  // another (e.g. entering an Ask User choice mode must also persist a default
  // choices_source, since calling setConfigField twice would race on stale
  // node.data.config).
  const setConfigFields = (patch: Record<string, unknown>) => {
    const merged = { ...node.data.config, ...patch };
    setConfigText(JSON.stringify(merged, null, 2));
    setConfigError(null);
    onChange({ config: merged });
  };

  const applyAnswerStructure = () => {
    try {
      const parsed = answerStructureText.trim() === "" ? {} : JSON.parse(answerStructureText);
      setConfigField("answer_expected_structure", parsed);
      setAnswerStructureError(null);
    } catch {
      setAnswerStructureError("Invalid JSON — not applied.");
    }
  };

  const applyFilterKeywords = () => {
    const keywords = filterKeywordsText
      .split(",")
      .map((k) => k.trim())
      .filter(Boolean);
    setConfigField("keywords", keywords);
  };

  const applyHttpHeaders = () => {
    if (httpHeadersText.trim() === "") {
      setConfigField("headers", {});
      setHttpHeadersError(null);
      return;
    }
    try {
      const parsed = JSON.parse(httpHeadersText);
      if (typeof parsed !== "object" || Array.isArray(parsed) || parsed === null) {
        setHttpHeadersError("Headers must be a JSON object — not applied.");
        return;
      }
      setConfigField("headers", parsed);
      setHttpHeadersError(null);
    } catch {
      setHttpHeadersError("Invalid JSON — not applied.");
    }
  };

  // Full replace, not a merge — an AI proposal stands in for the whole
  // config, unlike setConfigField's single-key patch above.
  const acceptAiProposal = (proposed: Record<string, unknown>) => {
    setConfigText(JSON.stringify(proposed, null, 2));
    setConfigError(null);
    onChange({ config: proposed });
    setAiAssistOpen(false);
  };

  // Only the answer_expected_structure key, via setConfigField's single-key
  // patch — unlike acceptAiProposal above, an Answer Expected Structure
  // proposal stands in for just this one field, not the whole config.
  const acceptAiStructureProposal = (proposed: Record<string, unknown>) => {
    setAnswerStructureText(JSON.stringify(proposed, null, 2));
    setAnswerStructureError(null);
    setConfigField("answer_expected_structure", proposed);
    setStructureAiAssistOpen(false);
  };

  // get_answer excluded here — its own "chat with AI" lives in the Answer
  // Expected Structure section below instead of the generic Config (JSON) one, since only it has a Structure field
  // to scope the AI drafting to. The other four ASSISTABLE_NODE_TYPES are
  // unaffected.
  const showAiAssist = AI_CONFIG_ASSIST_NODE_TYPES.has(node.data.nodeType) && node.data.nodeType !== "get_answer";

  // Success Condition — only for an if_condition
  // whose single allowed child (IF_CONDITION_ALLOWED_CHILD_TYPES, enforced
  // at nest-time) is a Get Answer or Execute Query. Stored in this
  // if_condition's own config.success_condition, the same generic JSON slot
  // every other node's config uses.
  const showSuccessCondition =
    node.data.nodeType === "if_condition" && childNode !== null && IF_CONDITION_ALLOWED_CHILD_TYPES.has(childNode.data.nodeType);
  const successConditionOperators =
    childNode?.data.nodeType === "execute_query" ? EXECUTE_QUERY_SUCCESS_CONDITION_OPERATORS : GET_ANSWER_SUCCESS_CONDITION_OPERATORS;
  const successCondition = node.data.config.success_condition as Partial<SuccessCondition> | undefined;
  const successConditionOperator = successCondition?.operator ?? successConditionOperators[0];
  const successConditionValue = successCondition?.value ?? "";

  const updateSuccessCondition = (patch: Partial<SuccessCondition>) => {
    setConfigField("success_condition", {
      operator: successConditionOperator,
      value: successConditionValue,
      ...patch,
    });
  };

  // "Call Agent" target picker (call_agent only) — the
  // other active workflows in this same project (never cross-project, mirrored
  // server-side), excluding this workflow itself (a self-call is a cycle,
  // rejected at save). Sets config.target_workflow_id.
  const { data: projectWorkflows } = useWorkflows(projectId);
  const callAgentTargets = (projectWorkflows ?? []).filter(
    (w) => w.id !== workflowId && w.status === "active"
  );
  const selectedTargetId = (node.data.config.target_workflow_id as number | undefined) ?? "";

  // "Retry on failure" — shown only for retryable ACTION
  // nodes (RETRY_POLICY_NODE_TYPES; never ask_user/project_intervention). A
  // toggle that seeds/clears config.retry_policy, plus clamped max_attempts and
  // a backoff. Same clamp range the backend honors.
  const showRetryPolicy = RETRY_POLICY_NODE_TYPES.has(node.data.nodeType);
  const retryPolicy = node.data.config.retry_policy as Partial<RetryPolicyConfig> | undefined;
  const retryEnabled =
    !!retryPolicy && typeof retryPolicy.max_attempts === "number" && retryPolicy.max_attempts >= 2;
  const retryMaxAttempts =
    retryEnabled && typeof retryPolicy?.max_attempts === "number"
      ? Math.min(RETRY_POLICY_HARD_MAX_ATTEMPTS, Math.max(2, Math.round(retryPolicy.max_attempts)))
      : RETRY_POLICY_DEFAULT_MAX_ATTEMPTS;
  const retryBackoff =
    typeof retryPolicy?.backoff_seconds === "number" && retryPolicy.backoff_seconds >= 0
      ? retryPolicy.backoff_seconds
      : 0.5;
  const setRetryEnabled = (on: boolean) =>
    setConfigField("retry_policy", on ? { max_attempts: RETRY_POLICY_DEFAULT_MAX_ATTEMPTS, backoff_seconds: 0.5 } : null);
  const updateRetryPolicy = (patch: Partial<RetryPolicyConfig>) =>
    setConfigField("retry_policy", { max_attempts: retryMaxAttempts, backoff_seconds: retryBackoff, ...patch });

  // "Repeat Condition" + "Max Iterations" (repeat_until only, see
  // docs/AGENTS_ENGINE.md). Deliberately the *same*
  // field/operator/value builder as Success Condition above — never a second
  // condition language — evaluated against the loop-tail Get Answer's
  // response_value (the node the back-edge is drawn from). Only the
  // free-text operators are offered, matching if_condition's own Get Answer
  // case, since the backend restricts that tail node to a Get Answer.
  const repeatTailNode = node.data.nodeType === "repeat_until" ? findRepeatUntilTailNode(node, nodes, edges) : null;
  const repeatCondition = node.data.config.repeat_condition as Partial<SuccessCondition> | undefined;
  const repeatConditionOperator = repeatCondition?.operator ?? GET_ANSWER_SUCCESS_CONDITION_OPERATORS[0];
  const repeatConditionValue = repeatCondition?.value ?? "";

  const updateRepeatCondition = (patch: Partial<SuccessCondition>) => {
    setConfigField("repeat_condition", {
      operator: repeatConditionOperator,
      value: repeatConditionValue,
      ...patch,
    });
  };

  // Mandatory, never an infinite default — the compiler refuses to build a
  // repeat_until without a valid cap rather than inventing one, so this input
  // is clamped to the same [1, REPEAT_UNTIL_HARD_MAX_ITERATIONS] range the
  // engine will actually honor. Same shape as ForEach's own Max Parallel
  // Executions above.
  const rawMaxIterations = node.data.config.max_iterations;
  const maxIterations =
    typeof rawMaxIterations === "number" && Number.isFinite(rawMaxIterations)
      ? Math.min(REPEAT_UNTIL_HARD_MAX_ITERATIONS, Math.max(1, Math.round(rawMaxIterations)))
      : REPEAT_UNTIL_DEFAULT_MAX_ITERATIONS;
  const updateMaxIterations = (raw: string) => {
    const parsed = Number.parseInt(raw, 10);
    const clamped = Number.isFinite(parsed)
      ? Math.min(REPEAT_UNTIL_HARD_MAX_ITERATIONS, Math.max(1, parsed))
      : REPEAT_UNTIL_DEFAULT_MAX_ITERATIONS;
    setConfigField("max_iterations", clamped);
  };

  // "Response Value" (Get Answer only) — sourced
  // from config.answer_expected_structure's *applied* value (node.data.config,
  // not the possibly-unapplied answerStructureText), same as how Success
  // Condition reads node.data.config rather than local unsaved text. Only
  // scalar-valued top-level keys are offered — arrays/objects are excluded,
  // since there's no execution engine yet to resolve a nested path against.
  const answerExpectedStructure =
    (node.data.config.answer_expected_structure as Record<string, unknown> | undefined) ?? {};
  const answerStructureScalarKeys = Object.entries(answerExpectedStructure)
    .filter(([, value]) => isJsonScalar(value))
    .map(([key]) => key);
  const responseValue = node.data.config.response_value as Partial<ResponseValueSelection> | undefined;
  // A previously selected key that no longer exists (removed, or its value
  // changed to a list/object) falls back to unselected rather than showing
  // a stale option the dropdown doesn't actually have.
  const selectedResponseKey =
    responseValue?.key && answerStructureScalarKeys.includes(responseValue.key) ? responseValue.key : "";

  const updateResponseValue = (key: string) => {
    if (!key) {
      setConfigField("response_value", null);
      return;
    }
    const rawValue = answerExpectedStructure[key];
    const value = isJsonScalar(rawValue) ? rawValue : null;
    setConfigField("response_value", { key, value } satisfies ResponseValueSelection);
  };

  // "Loop Items" (ForEach only) — see
  // findLoopItemsSourceNode's comment for how the feeding Get Answer node is
  // found. Offers that node's Answer Expected Structure's *array-typed* top-
  // level keys — the inverse selection from Response Value above, which
  // offers scalar keys.
  const loopItemsSourceNode = node.data.nodeType === "for_each" ? findLoopItemsSourceNode(node, nodes, edges) : null;
  const loopItemsSourceStructure =
    (loopItemsSourceNode?.data.config.answer_expected_structure as Record<string, unknown> | undefined) ?? {};
  const loopItemsArrayKeys = arrayTypedKeys(loopItemsSourceStructure);
  const loopItems = node.data.config.loop_items as Partial<LoopItemsSelection> | undefined;
  const selectedLoopItemsKey = loopItems?.key && loopItemsArrayKeys.includes(loopItems.key) ? loopItems.key : "";

  const updateLoopItems = (key: string) => {
    setConfigField("loop_items", key ? ({ key } satisfies LoopItemsSelection) : null);
  };

  // "Max Parallel Executions" (ForEach only) —
  // how many of this loop's own real iterations run concurrently
  // (get_answer_runner.py's `_run_concurrently`) instead of one at a time.
  // Clamped client-side to the exact same [1, FOR_EACH_HARD_MAX_PARALLEL_EXECUTIONS]
  // range the runner itself enforces, so the number input can never show a
  // value the backend wouldn't actually honor.
  const rawMaxParallelExecutions = node.data.config.max_parallel_executions;
  const maxParallelExecutions =
    typeof rawMaxParallelExecutions === "number" && Number.isFinite(rawMaxParallelExecutions)
      ? Math.min(FOR_EACH_HARD_MAX_PARALLEL_EXECUTIONS, Math.max(1, Math.round(rawMaxParallelExecutions)))
      : FOR_EACH_DEFAULT_MAX_PARALLEL_EXECUTIONS;
  const updateMaxParallelExecutions = (raw: string) => {
    const parsed = Number.parseInt(raw, 10);
    const clamped = Number.isFinite(parsed)
      ? Math.min(FOR_EACH_HARD_MAX_PARALLEL_EXECUTIONS, Math.max(1, parsed))
      : FOR_EACH_DEFAULT_MAX_PARALLEL_EXECUTIONS;
    setConfigField("max_parallel_executions", clamped);
  };

  // "Attribute to Extract" (json_extraction only)
  // — only meaningful nested inside a ForEach (parent_node, possibly through
  // one or more Group containers — findEnclosingForEach), since this node
  // processes each loop iteration's item. Offers the ForEach loop's own
  // resolved Loop Items array's first sample element's top-level keys —
  // empty (and the dropdown disabled) for a scalar array, which has no
  // per-item attributes.
  const extractAttributeForEachParent = findEnclosingForEach(node, nodes);
  const extractAttributeLoopItemsKey = (extractAttributeForEachParent?.data.config.loop_items as Partial<LoopItemsSelection> | undefined)?.key;
  const extractAttributeSourceNode = extractAttributeForEachParent
    ? findLoopItemsSourceNode(extractAttributeForEachParent, nodes, edges)
    : null;
  const extractAttributeSourceStructure =
    (extractAttributeSourceNode?.data.config.answer_expected_structure as Record<string, unknown> | undefined) ?? {};
  const extractAttributeArraySample =
    extractAttributeLoopItemsKey && Array.isArray(extractAttributeSourceStructure[extractAttributeLoopItemsKey])
      ? (extractAttributeSourceStructure[extractAttributeLoopItemsKey] as unknown[])
      : [];
  const extractAttributeKeys = loopItemAttributeKeys(extractAttributeArraySample);
  const extractAttribute = node.data.config.extract_attribute as Partial<ExtractAttributeSelection> | undefined;
  const selectedExtractAttributeKey =
    extractAttribute?.key && extractAttributeKeys.includes(extractAttribute.key) ? extractAttribute.key : "";

  const updateExtractAttribute = (key: string) => {
    setConfigField("extract_attribute", key ? ({ key } satisfies ExtractAttributeSelection) : null);
  };

  // Prompt Builder's "ForEach" Workflow Input source (get_answer
  // only) — same structural rule and
  // `loopItemAttributeKeys` resolution as Attribute to Extract above, applied
  // to this Get Answer node itself rather than a json_extraction node. Null
  // (no ForEach option offered) both when not nested in a loop at all and
  // when the enclosing ForEach has a blank Label, since workflow_input steps
  // reference source nodes by Label, not id.
  const promptBuilderForEachParent = node.data.nodeType === "get_answer" ? findEnclosingForEach(node, nodes) : null;
  const promptBuilderForEachLoopItemsKey = (promptBuilderForEachParent?.data.config.loop_items as Partial<LoopItemsSelection> | undefined)?.key;
  const promptBuilderForEachSourceNode = promptBuilderForEachParent
    ? findLoopItemsSourceNode(promptBuilderForEachParent, nodes, edges)
    : null;
  const promptBuilderForEachSourceStructure =
    (promptBuilderForEachSourceNode?.data.config.answer_expected_structure as Record<string, unknown> | undefined) ?? {};
  const promptBuilderForEachArraySample =
    promptBuilderForEachLoopItemsKey && Array.isArray(promptBuilderForEachSourceStructure[promptBuilderForEachLoopItemsKey])
      ? (promptBuilderForEachSourceStructure[promptBuilderForEachLoopItemsKey] as unknown[])
      : [];
  const promptBuilderForEachNode: ConnectedForEachNode | null =
    promptBuilderForEachParent && promptBuilderForEachParent.data.label.trim()
      ? {
          id: promptBuilderForEachParent.id,
          label: promptBuilderForEachParent.data.label,
          attributeKeys: loopItemAttributeKeys(promptBuilderForEachArraySample),
        }
      : null;

  // "Groups of Catalog Data" (`catalog_data` only)
  // — a multi-select, not a single dropdown: a node can hold several of the
  // four atomic groups at once (config.catalog_data_groups: CatalogDataGroup[]).
  const catalogDataGroups = Array.isArray(node.data.config.catalog_data_groups)
    ? (node.data.config.catalog_data_groups as CatalogDataGroup[])
    : [];
  const toggleCatalogDataGroup = (group: CatalogDataGroup) => {
    const next = catalogDataGroups.includes(group)
      ? catalogDataGroups.filter((g) => g !== group)
      : [...catalogDataGroups, group];
    setConfigField("catalog_data_groups", next);
  };

  // Get Answer's "Prompt Builder" — a
  // "Workflow Input" step can only reference a Catalog Data/Variable node
  // *directly connected to this Get Answer node by an edge*, the same rule
  // the execution view's Content panels already use for "attached" nodes.
  const [promptBuilderOpen, setPromptBuilderOpen] = useState(false);
  // Incremental Variable's own "Increment Value Editor" open state
  // — same pattern as promptBuilderOpen above.
  const [incrementValueDialogOpen, setIncrementValueDialogOpen] = useState(false);
  const connectedNodeIds = new Set(
    edges.filter((e) => e.source === node.id || e.target === node.id).map((e) => (e.source === node.id ? e.target : e.source))
  );
  // Only nodes with a non-empty label are offered — a Workflow Input step
  // references its source node by (nodeType, label) rather than id (survives
  // graph saves, which reassign every node's id — see PromptBuilderStep's
  // comment in types/agentsStudio.ts), so a blank label can't be picked here.
  const connectedCatalogDataNodes = nodes
    .filter((n) => connectedNodeIds.has(n.id) && n.data.nodeType === "catalog_data" && n.data.label.trim())
    .map((n) => ({
      id: n.id,
      label: n.data.label,
      groups: Array.isArray(n.data.config.catalog_data_groups) ? (n.data.config.catalog_data_groups as CatalogDataGroup[]) : [],
    }));
  const connectedVariableNodes = nodes
    .filter((n) => connectedNodeIds.has(n.id) && n.data.nodeType === "custom_input" && n.data.label.trim())
    .map((n) => ({ id: n.id, label: n.data.label }));
  // Document is its own node type (not a Variable sub-type), offered as a distinct "Documents" optgroup in the
  // Workflow Input picker.
  const connectedDocumentNodes = nodes
    .filter((n) => connectedNodeIds.has(n.id) && n.data.nodeType === "document" && n.data.label.trim())
    .map((n) => ({ id: n.id, label: n.data.label }));
  // Ask User nodes connected to this Get Answer node — a downstream prompt can reference an Ask User node's answer like a
  // Variable's content; the backend already resolves nodeType "ask_user".
  const connectedAskUserNodes = nodes
    .filter((n) => connectedNodeIds.has(n.id) && n.data.nodeType === "ask_user" && n.data.label.trim())
    .map((n) => ({ id: n.id, label: n.data.label }));
  // HTTP Tool nodes connected to this Get Answer node
  // — a downstream prompt can reference an HTTP Tool node's response body like
  // a Variable's content; the backend resolves nodeType "http_tool".
  const connectedHttpToolNodes = nodes
    .filter((n) => connectedNodeIds.has(n.id) && n.data.nodeType === "http_tool" && n.data.label.trim())
    .map((n) => ({ id: n.id, label: n.data.label }));
  // Filter Relevant Items / Chunk Input nodes connected to this Get Answer node
  // — a downstream prompt can reference their kept-list
  // / chunks text like a Variable; the backend resolves those nodeTypes.
  const connectedTransformNodes = nodes
    .filter(
      (n) =>
        connectedNodeIds.has(n.id) &&
        (n.data.nodeType === "filter_relevant_items" || n.data.nodeType === "chunk_input") &&
        n.data.label.trim()
    )
    .map((n) => ({ id: n.id, label: n.data.label, nodeType: n.data.nodeType as "filter_relevant_items" | "chunk_input" }));
  // Upstream nodes whose output a Filter Relevant Items / Chunk Input node can
  // read as its source — any connected, labeled node
  // that produces a referenceable output. The backend resolves the source by
  // label (`transforms._resolve_source_output`); nodeType is kept for display
  // + the get_answer itemsKey affordance.
  const REFERENCEABLE_SOURCE_TYPES: WorkflowNodeType[] = [
    "catalog_data",
    "custom_input",
    "document",
    "get_answer",
    "execute_query",
    "http_tool",
    "filter_relevant_items",
    "chunk_input",
    "ask_user",
  ];
  const connectedSourceNodes = nodes
    .filter(
      (n) =>
        connectedNodeIds.has(n.id) &&
        n.data.label.trim() &&
        n.id !== node.id &&
        REFERENCEABLE_SOURCE_TYPES.includes(n.data.nodeType)
    )
    .map((n) => ({ id: n.id, label: n.data.label, nodeType: n.data.nodeType }));
  // Surfaced in the dialog so a connected-but-unlabeled node doesn't just
  // silently vanish from the picker with no explanation — the previous
  // "connect a node first" hint was misleading once a node could be
  // connected yet still excluded for lacking a label.
  const unlabeledConnectedNodeCount = nodes.filter(
    (n) =>
      connectedNodeIds.has(n.id) &&
      (n.data.nodeType === "catalog_data" ||
        n.data.nodeType === "custom_input" ||
        n.data.nodeType === "document" ||
        n.data.nodeType === "ask_user" ||
        n.data.nodeType === "http_tool" ||
        n.data.nodeType === "filter_relevant_items" ||
        n.data.nodeType === "chunk_input") &&
      !n.data.label.trim()
  ).length;
  const promptBuilderSteps = (node.data.config.prompt_builder as PromptBuilderConfig | undefined)?.steps ?? [];
  const updatePromptBuilderSteps = (steps: PromptBuilderStep[]) => setConfigField("prompt_builder", { steps });

  // "Filter" (catalog_data only) — only shown
  // when this node has an edge directly connecting it to a JSON Extraction
  // node (findConnectedJsonExtraction).
  const connectedJsonExtractionNode = findConnectedJsonExtraction(node, nodes, edges);
  const catalogFilterFieldOptions = catalogDataGroups.flatMap((group) => CATALOG_FILTER_FIELDS_BY_GROUP[group]);
  const catalogFilter = node.data.config.filter as Partial<CatalogDataFilter> | undefined;
  const catalogFilterEnabled = catalogFilter?.enabled ?? false;
  const selectedCatalogFilterField =
    catalogFilter?.field && catalogFilterFieldOptions.some((f) => f.key === catalogFilter.field) ? catalogFilter.field : "";
  const catalogFilterOperator = catalogFilter?.operator ?? "in";
  const connectedJsonExtractionAttributeKey =
    (connectedJsonExtractionNode?.data.config.extract_attribute as Partial<ExtractAttributeSelection> | undefined)?.key ?? "";

  const updateCatalogFilter = (patch: Partial<CatalogDataFilter>) => {
    setConfigField("filter", {
      enabled: catalogFilterEnabled,
      field: selectedCatalogFilterField,
      operator: catalogFilterOperator,
      ...patch,
    });
  };

  // Execute Query's "Query Content" — Manual
  // free text, or the real Response Value of a linked Get Answer node,
  // restricted to a Get Answer node *directly connected to this node by an
  // edge* (connectedNodeIds, same "attached" rule Prompt Builder's own
  // Workflow Input picker already uses) with a non-empty Label (referenced
  // by (nodeType, label), not id — same reference convention every other
  // cross-node reference in this app uses).
  const connectedGetAnswerNodes = nodes
    .filter((n) => connectedNodeIds.has(n.id) && n.data.nodeType === "get_answer" && n.data.label.trim())
    .map((n) => ({ id: n.id, label: n.data.label, config: n.data.config }));
  const queryContent = node.data.config.query_content as Partial<QueryContentSelection> | undefined;
  const queryContentSource = queryContent?.source === "response_value" ? "response_value" : "manual";
  const selectedQueryContentNode =
    queryContent?.source === "response_value"
      ? connectedGetAnswerNodes.find((n) => n.label === queryContent.nodeLabel)
      : undefined;

  const applyQueryContentText = () => {
    setConfigField("query_content", { source: "manual", text: queryContentText } satisfies QueryContentSelection);
  };
  const updateQueryContentSource = (source: "manual" | "response_value") => {
    if (source === "manual") {
      setConfigField("query_content", { source: "manual", text: queryContentText } satisfies QueryContentSelection);
    } else {
      setConfigField("query_content", { source: "response_value", nodeLabel: "" } satisfies QueryContentSelection);
    }
  };
  const updateQueryContentNodeLabel = (nodeLabel: string) => {
    setConfigField("query_content", { source: "response_value", nodeLabel } satisfies QueryContentSelection);
  };

  // Incremental Variable's "Increment Value Editor" (an ordered step list
  // close to Get Answer's own Prompt Builder) — only meaningful
  // once this custom_input node is itself nested inside a ForEach; its
  // "Related Item" picker is restricted to a Get Answer/Execute Query/
  // Catalog Data node *nested in that exact same ForEach* (an unlooped
  // action has one value, not "iteration elements" to accumulate), or the
  // ForEach itself for its own current loop item attribute — mirrors
  // promptBuilderForEachNode's own computation above exactly, just for this
  // (Incremental) node instead of a Get Answer one.
  const incrementalEnclosingForEach = findEnclosingForEach(node, nodes);
  const incrementValueRelatedNodes: RelatedItemNode[] = incrementalEnclosingForEach
    ? nodes
        .filter(
          (n) =>
            (n.data.nodeType === "get_answer" || n.data.nodeType === "execute_query" || n.data.nodeType === "catalog_data") &&
            n.data.label.trim() &&
            findEnclosingForEach(n, nodes)?.id === incrementalEnclosingForEach.id
        )
        .map((n) => ({ id: n.id, label: n.data.label, nodeType: n.data.nodeType as RelatedItemNode["nodeType"] }))
    : [];
  const incrementValueLoopItemsSourceNode = incrementalEnclosingForEach
    ? findLoopItemsSourceNode(incrementalEnclosingForEach, nodes, edges)
    : null;
  const incrementValueLoopItemsKey = (incrementalEnclosingForEach?.data.config.loop_items as Partial<LoopItemsSelection> | undefined)?.key;
  const incrementValueSourceStructure =
    (incrementValueLoopItemsSourceNode?.data.config.answer_expected_structure as Record<string, unknown> | undefined) ?? {};
  const incrementValueArraySample =
    incrementValueLoopItemsKey && Array.isArray(incrementValueSourceStructure[incrementValueLoopItemsKey])
      ? (incrementValueSourceStructure[incrementValueLoopItemsKey] as unknown[])
      : [];
  const incrementValueForEachNode: RelatedForEachNode | null =
    incrementalEnclosingForEach && incrementalEnclosingForEach.data.label.trim()
      ? {
          id: incrementalEnclosingForEach.id,
          label: incrementalEnclosingForEach.data.label,
          attributeKeys: loopItemAttributeKeys(incrementValueArraySample),
        }
      : null;
  const incrementValueSteps = (node.data.config.increment_value_steps as IncrementValueStep[] | undefined) ?? [];
  const updateIncrementValueSteps = (steps: IncrementValueStep[]) => setConfigField("increment_value_steps", steps);

  // ask_user config — the question is the same
  // Prompt Builder as Get Answer (reused above); these drive how the chat
  // user answers and where a choice list comes from.
  const askUserAnswerMode = (node.data.config.answer_mode as AskUserAnswerMode | undefined) ?? "free_text";
  const askUserChoicesSource = (node.data.config.choices_source as AskUserChoicesSource | undefined) ?? "static";
  const askUserChoices = (node.data.config.choices as string[] | undefined) ?? [];
  // For choices_source: "workflow_input" — any connected node with a label,
  // same "attached by an edge" rule Prompt Builder's own picker uses.
  const askUserChoicesSourceNodes = nodes
    .filter((n) => connectedNodeIds.has(n.id) && n.data.label.trim() && n.id !== node.id)
    .map((n) => ({ id: n.id, label: n.data.label }));

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-sm font-semibold text-foreground">{NODE_TYPE_LABELS[node.data.nodeType]}</h3>
        <button type="button" onClick={onDelete} className="shrink-0 text-xs text-error hover:underline">
          Delete node
        </button>
      </div>
      {node.data.nodeType !== "group" && (
        <p className="text-xs text-muted-foreground">
          Stored and validated as part of the graph, but nothing executes it yet — no run engine exists until a
          later build step.
        </p>
      )}
      <div className="space-y-1">
        <label className="text-xs font-medium text-muted-foreground">Label</label>
        <Input
          value={node.data.label}
          onChange={(e) => onChange({ label: e.target.value })}
          placeholder={NODE_TYPE_LABELS[node.data.nodeType]}
        />
      </div>
      {node.data.nodeType === "prompt" && (
        <div className="space-y-1">
          <label className="text-xs font-medium text-muted-foreground">Type</label>
          <Select
            data-testid="prompt-trigger-type"
            value={(node.data.config.trigger_type as PromptTriggerType) ?? "explore_data_source"}
            onChange={(e) => setConfigField("trigger_type", e.target.value)}
          >
            {Object.entries(PROMPT_TRIGGER_TYPE_LABELS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </Select>
        </div>
      )}
      {node.data.nodeType === "custom_input" && (
        <div className="space-y-1">
          <label className="text-xs font-medium text-muted-foreground">Sub-type</label>
          <Select
            data-testid="custom-input-subtype"
            value={(node.data.config.input_type as CustomInputType) ?? "url"}
            onChange={(e) => setConfigField("input_type", e.target.value)}
          >
            {Object.entries(CUSTOM_INPUT_TYPE_LABELS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </Select>
        </div>
      )}
      {node.data.nodeType === "custom_input" && node.data.config.input_type === "incremental" && (
        <div data-testid="increment-value" className="space-y-2 border-t border-border pt-3">
          <h4 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Increment Value</h4>
          {!incrementalEnclosingForEach ? (
            <p className="text-xs text-muted-foreground">
              This Variable must be nested inside a ForEach loop to configure an Increment Value.
            </p>
          ) : (
            <>
              <div className="flex items-center justify-between rounded-lg border border-border bg-muted/10 px-3 py-2">
                <p className="truncate text-xs text-muted-foreground" data-testid="increment-value-summary">
                  {incrementValueSteps.length === 0
                    ? "No steps yet"
                    : `${incrementValueSteps.length} step${incrementValueSteps.length === 1 ? "" : "s"}`}
                </p>
                <button
                  type="button"
                  data-testid="increment-value-edit"
                  onClick={() => setIncrementValueDialogOpen(true)}
                  className="shrink-0 text-xs font-medium text-primary hover:underline"
                >
                  Edit
                </button>
              </div>
              <IncrementValueDialog
                open={incrementValueDialogOpen}
                onOpenChange={setIncrementValueDialogOpen}
                steps={incrementValueSteps}
                onChange={updateIncrementValueSteps}
                relatedNodes={incrementValueRelatedNodes}
                forEachNode={incrementValueForEachNode}
              />
            </>
          )}
        </div>
      )}
      {node.data.nodeType === "catalog_data" && (
        <div data-testid="catalog-data-groups" className="space-y-1">
          <label className="text-xs font-medium text-muted-foreground">Groups of Catalog Data</label>
          <div className="space-y-1.5">
            {CATALOG_DATA_GROUPS.map((group) => (
              <label key={group} className="flex items-center gap-2 text-sm text-foreground">
                <input
                  type="checkbox"
                  data-testid={`catalog-data-group-${group}`}
                  checked={catalogDataGroups.includes(group)}
                  onChange={() => toggleCatalogDataGroup(group)}
                  className="h-4 w-4 rounded border-border text-primary focus:ring-primary"
                />
                {CATALOG_DATA_GROUP_LABELS[group]}
              </label>
            ))}
          </div>
        </div>
      )}
      {node.data.nodeType === "catalog_data" && connectedJsonExtractionNode && (
        <div data-testid="catalog-data-filter" className="space-y-2 border-t border-border pt-3">
          <label className="flex items-center gap-2 text-sm text-foreground">
            <Checkbox
              data-testid="catalog-filter-enabled"
              checked={catalogFilterEnabled}
              onChange={(e) => updateCatalogFilter({ enabled: e.target.checked })}
            />
            Filter
          </label>
          {catalogFilterEnabled && (
            <>
              <div className="space-y-1">
                <label className="text-xs font-medium text-muted-foreground">Catalog data element</label>
                <Select
                  data-testid="catalog-filter-field"
                  value={selectedCatalogFilterField}
                  onChange={(e) => updateCatalogFilter({ field: e.target.value })}
                >
                  <option value="">
                    {catalogFilterFieldOptions.length === 0 ? "Select a Catalog Data Group first" : "Select a field…"}
                  </option>
                  {catalogFilterFieldOptions.map((field) => (
                    <option key={field.key} value={field.key}>
                      {field.label}
                    </option>
                  ))}
                </Select>
              </div>
              <div className="space-y-1">
                <label className="text-xs font-medium text-muted-foreground">Operator</label>
                <Select
                  data-testid="catalog-filter-operator"
                  value={catalogFilterOperator}
                  onChange={(e) => updateCatalogFilter({ operator: e.target.value as CatalogFilterOperator })}
                >
                  {(Object.keys(CATALOG_FILTER_OPERATOR_LABELS) as CatalogFilterOperator[]).map((op) => (
                    <option key={op} value={op}>
                      {CATALOG_FILTER_OPERATOR_LABELS[op]}
                    </option>
                  ))}
                </Select>
              </div>
              <div className="space-y-1">
                <label className="text-xs font-medium text-muted-foreground">JSON Extraction Attribute (static)</label>
                <Input
                  data-testid="catalog-filter-json-attribute"
                  value={connectedJsonExtractionAttributeKey || "No attribute selected yet"}
                  readOnly
                  className="bg-muted/40 text-muted-foreground"
                />
              </div>
            </>
          )}
        </div>
      )}
      {node.data.nodeType === "execute_query" && (
        <div data-testid="query-content" className="space-y-2 border-t border-border pt-3">
          <h4 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Query Content</h4>
          <div className="space-y-1">
            <label className="text-xs font-medium text-muted-foreground">Source</label>
            <Select
              data-testid="query-content-source"
              value={queryContentSource}
              onChange={(e) => updateQueryContentSource(e.target.value as "manual" | "response_value")}
            >
              <option value="manual">Manual</option>
              <option value="response_value">Response Value</option>
            </Select>
          </div>
          {queryContentSource === "manual" ? (
            <div className="space-y-1">
              <label className="text-xs font-medium text-muted-foreground">Query (SQL)</label>
              <textarea
                data-testid="query-content-manual-text"
                rows={5}
                value={queryContentText}
                onChange={(e) => setQueryContentText(e.target.value)}
                onBlur={applyQueryContentText}
                placeholder="SELECT ..."
                className="w-full rounded-lg border border-border bg-background px-2 py-1.5 font-mono text-xs text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
              />
            </div>
          ) : (
            <>
              <div className="space-y-1">
                <label className="text-xs font-medium text-muted-foreground">Get Answer node</label>
                <Select
                  data-testid="query-content-node-select"
                  value={selectedQueryContentNode?.label ?? ""}
                  onChange={(e) => updateQueryContentNodeLabel(e.target.value)}
                >
                  <option value="">
                    {connectedGetAnswerNodes.length === 0 ? "Connect a Get Answer node first" : "Select a node…"}
                  </option>
                  {connectedGetAnswerNodes.map((n) => (
                    <option key={n.id} value={n.label}>
                      {n.label}
                    </option>
                  ))}
                </Select>
                <p className="text-xs text-muted-foreground">
                  Runs that node&apos;s real answer for each message — never a fixed sample value.
                </p>
              </div>
              <div className="space-y-1">
                <label className="text-xs font-medium text-muted-foreground">Response Value key (static)</label>
                <Input
                  data-testid="query-content-response-value-key"
                  value={
                    (selectedQueryContentNode?.config as { response_value?: Partial<ResponseValueSelection> } | undefined)
                      ?.response_value?.key || "No Response Value selected on that node yet"
                  }
                  readOnly
                  className="bg-muted/40 text-muted-foreground"
                />
              </div>
            </>
          )}
        </div>
      )}
      {node.data.nodeType === "get_answer" && (
        <div className="space-y-1">
          <label className="text-xs font-medium text-muted-foreground">Prompt Builder</label>
          <div className="flex items-center justify-between rounded-lg border border-border bg-muted/10 px-3 py-2">
            <p className="truncate text-xs text-muted-foreground" data-testid="prompt-builder-summary">
              {promptBuilderSteps.length === 0
                ? "No steps yet"
                : `${promptBuilderSteps.length} step${promptBuilderSteps.length === 1 ? "" : "s"}`}
            </p>
            <button
              type="button"
              data-testid="prompt-builder-edit"
              onClick={() => setPromptBuilderOpen(true)}
              className="shrink-0 text-xs font-medium text-primary hover:underline"
            >
              Edit
            </button>
          </div>
          <PromptBuilderDialog
            open={promptBuilderOpen}
            onOpenChange={setPromptBuilderOpen}
            steps={promptBuilderSteps}
            onChange={updatePromptBuilderSteps}
            catalogNodes={connectedCatalogDataNodes}
            variableNodes={connectedVariableNodes}
            documentNodes={connectedDocumentNodes}
            askUserNodes={connectedAskUserNodes}
            httpToolNodes={connectedHttpToolNodes}
            transformNodes={connectedTransformNodes}
            unlabeledConnectedNodeCount={unlabeledConnectedNodeCount}
            answerExpectedStructure={answerExpectedStructure}
            forEachNode={promptBuilderForEachNode}
          />
        </div>
      )}
      {node.data.nodeType === "ask_user" && (
        <div data-testid="ask-user-config" className="space-y-3">
          <div className="space-y-1">
            <label className="text-xs font-medium text-muted-foreground">Question (Prompt Builder)</label>
            <div className="flex items-center justify-between rounded-lg border border-border bg-muted/10 px-3 py-2">
              <p className="truncate text-xs text-muted-foreground" data-testid="ask-user-question-summary">
                {promptBuilderSteps.length === 0
                  ? "No steps yet"
                  : `${promptBuilderSteps.length} step${promptBuilderSteps.length === 1 ? "" : "s"}`}
              </p>
              <button
                type="button"
                data-testid="ask-user-question-edit"
                onClick={() => setPromptBuilderOpen(true)}
                className="shrink-0 text-xs font-medium text-primary hover:underline"
              >
                Edit
              </button>
            </div>
            <PromptBuilderDialog
              open={promptBuilderOpen}
              onOpenChange={setPromptBuilderOpen}
              steps={promptBuilderSteps}
              onChange={updatePromptBuilderSteps}
              catalogNodes={connectedCatalogDataNodes}
              variableNodes={connectedVariableNodes}
              documentNodes={connectedDocumentNodes}
              askUserNodes={connectedAskUserNodes}
              httpToolNodes={connectedHttpToolNodes}
              transformNodes={connectedTransformNodes}
              unlabeledConnectedNodeCount={unlabeledConnectedNodeCount}
              answerExpectedStructure={answerExpectedStructure}
              forEachNode={promptBuilderForEachNode}
            />
          </div>
          <div className="space-y-1">
            <label className="text-xs font-medium text-muted-foreground">Answer mode</label>
            <select
              data-testid="ask-user-answer-mode"
              value={askUserAnswerMode}
              onChange={(e) => {
                // Entering a choice mode must persist a choices_source (the
                // dropdown below *shows* "static" by default but wouldn't write
                // it unless changed — the backend then saw no source at all).
                const mode = e.target.value;
                if (mode !== "free_text" && !node.data.config.choices_source) {
                  setConfigFields({ answer_mode: mode, choices_source: "static" });
                } else {
                  setConfigField("answer_mode", mode);
                }
              }}
              className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
            >
              {(Object.keys(ASK_USER_ANSWER_MODE_LABELS) as AskUserAnswerMode[]).map((mode) => (
                <option key={mode} value={mode}>
                  {ASK_USER_ANSWER_MODE_LABELS[mode]}
                </option>
              ))}
            </select>
          </div>
          {askUserAnswerMode !== "free_text" && (
            <div className="space-y-2 border-t border-border pt-3">
              <div className="space-y-1">
                <label className="text-xs font-medium text-muted-foreground">Choices from</label>
                <select
                  data-testid="ask-user-choices-source"
                  value={askUserChoicesSource}
                  onChange={(e) => setConfigField("choices_source", e.target.value)}
                  className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
                >
                  {(Object.keys(ASK_USER_CHOICES_SOURCE_LABELS) as AskUserChoicesSource[]).map((source) => (
                    <option key={source} value={source}>
                      {ASK_USER_CHOICES_SOURCE_LABELS[source]}
                    </option>
                  ))}
                </select>
              </div>
              {askUserChoicesSource === "static" && (
                <div className="space-y-1">
                  <label className="text-xs font-medium text-muted-foreground">Choices (one per line)</label>
                  <textarea
                    data-testid="ask-user-static-choices"
                    rows={4}
                    value={askUserChoices.join("\n")}
                    onChange={(e) =>
                      setConfigField(
                        "choices",
                        e.target.value.split("\n").map((c) => c.trim()).filter(Boolean)
                      )
                    }
                    className="w-full rounded-lg border border-border bg-background px-3 py-2 font-mono text-xs text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
                  />
                </div>
              )}
              {askUserChoicesSource === "workflow_input" && (
                <div className="space-y-1">
                  <label className="text-xs font-medium text-muted-foreground">Source node (its output is the choice list)</label>
                  <select
                    data-testid="ask-user-choices-source-node"
                    value={(node.data.config.choices_source_label as string | undefined) ?? ""}
                    onChange={(e) => setConfigField("choices_source_label", e.target.value)}
                    className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
                  >
                    <option value="">— select a connected node —</option>
                    {askUserChoicesSourceNodes.map((n) => (
                      <option key={n.id} value={n.label}>
                        {n.label}
                      </option>
                    ))}
                  </select>
                </div>
              )}
              {askUserChoicesSource === "llm_generated" && (
                <p className="text-xs text-muted-foreground">
                  The LLM generates the choices from the question when the run reaches this node.
                </p>
              )}
            </div>
          )}
        </div>
      )}
      {node.data.nodeType === "get_answer" && (
        <div data-testid="answer-expected-structure" className="space-y-2 border-t border-border pt-3">
          <h4 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
            Answer Expected Structure
          </h4>
          <div className="space-y-1">
            <label className="text-xs font-medium text-muted-foreground">Structure (JSON)</label>
            <div className="relative">
              <textarea
                data-testid="answer-structure-textarea"
                rows={5}
                value={answerStructureText}
                onChange={(e) => setAnswerStructureText(e.target.value)}
                onBlur={applyAnswerStructure}
                className="w-full rounded-lg border border-border bg-background px-2 py-1.5 pb-8 font-mono text-xs text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
              />
              <button
                type="button"
                data-testid="structure-ai-assist-toggle"
                aria-label="Chat with AI to draft this structure"
                title="Chat with AI to draft this structure"
                onClick={() => setStructureAiAssistOpen((v) => !v)}
                className="absolute bottom-2 right-2 flex h-6 w-6 items-center justify-center rounded-full border border-border bg-background text-primary shadow-sm hover:bg-muted"
              >
                <ChatIcon />
              </button>
            </div>
            {answerStructureError && <p className="text-xs text-error">{answerStructureError}</p>}
            {structureAiAssistOpen && (
              <AnswerStructureAiAssistPopover
                workflowId={workflowId}
                currentStructure={answerExpectedStructure}
                onAccept={acceptAiStructureProposal}
                onClose={() => setStructureAiAssistOpen(false)}
              />
            )}
          </div>
          <div className="space-y-1">
            <label className="text-xs font-medium text-muted-foreground">Response Value</label>
            <Select
              data-testid="response-value-select"
              value={selectedResponseKey}
              onChange={(e) => updateResponseValue(e.target.value)}
            >
              <option value="">{answerStructureScalarKeys.length === 0 ? "No scalar fields yet" : "Select a field…"}</option>
              {answerStructureScalarKeys.map((key) => (
                <option key={key} value={key}>
                  {key}
                </option>
              ))}
            </Select>
            <p className="text-xs text-muted-foreground">
              Only scalar fields (string/number/boolean) — lists and nested objects are excluded.
            </p>
          </div>
          <div className="space-y-1 border-t border-border pt-3">
            <label className="flex items-center gap-2 text-xs font-medium text-muted-foreground">
              <input
                type="checkbox"
                data-testid="get-answer-stream"
                checked={node.data.config.stream === true}
                onChange={(e) => setConfigField("stream", e.target.checked)}
              />
              Stream this reply to the chat, token by token
            </label>
            <p className="text-xs text-muted-foreground">
              Only applies when this is the workflow&apos;s final answer node — its reply is generated as plain text
              and appears live in the chat as it&apos;s written, instead of all at once. Answer Expected Structure /
              Response Value don&apos;t apply to a streamed reply.
            </p>
          </div>
        </div>
      )}
      {showSuccessCondition && childNode && (
        <div data-testid="success-condition" className="space-y-2 border-t border-border pt-3">
          <h4 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Success Condition</h4>
          <div className="space-y-1">
            <label className="text-xs font-medium text-muted-foreground">
              {childNode.data.nodeType === "execute_query" ? "Action Label" : "Get Answer Action Label"} (static)
            </label>
            <Input
              data-testid="success-condition-label"
              value={childNode.data.label || NODE_TYPE_LABELS[childNode.data.nodeType]}
              readOnly
              className="bg-muted/40 text-muted-foreground"
            />
          </div>
          <div className="space-y-1">
            <label className="text-xs font-medium text-muted-foreground">Condition</label>
            <Select
              data-testid="success-condition-operator"
              value={successConditionOperator}
              onChange={(e) => updateSuccessCondition({ operator: e.target.value as SuccessConditionOperator })}
            >
              {successConditionOperators.map((op) => (
                <option key={op} value={op}>
                  {SUCCESS_CONDITION_OPERATOR_LABELS[op]}
                </option>
              ))}
            </Select>
          </div>
          <div className="space-y-1">
            <label className="text-xs font-medium text-muted-foreground">Value</label>
            <Input
              data-testid="success-condition-value"
              value={successConditionValue}
              onChange={(e) => updateSuccessCondition({ value: e.target.value })}
            />
          </div>
        </div>
      )}
      {node.data.nodeType === "call_agent" && (
        <div data-testid="call-agent" className="space-y-2 border-t border-border pt-3">
          <h4 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Target Agent</h4>
          <div className="space-y-1">
            <Select
              data-testid="call-agent-target"
              value={selectedTargetId}
              onChange={(e) =>
                setConfigField("target_workflow_id", e.target.value ? Number(e.target.value) : null)
              }
            >
              <option value="">
                {callAgentTargets.length === 0 ? "No other active agents in this project" : "Select an agent…"}
              </option>
              {callAgentTargets.map((w) => (
                <option key={w.id} value={w.id}>
                  {w.name}
                </option>
              ))}
            </Select>
            <p className="text-xs text-muted-foreground">
              Runs another agent in this project as a sub-workflow on the same message — its final answer becomes this
              node&apos;s output. Only active agents in this project (never cross-project), and a loop between agents
              is refused at save.
            </p>
          </div>
        </div>
      )}
      {(node.data.nodeType === "filter_relevant_items" || node.data.nodeType === "chunk_input") && (
        <div data-testid="transform-source" className="space-y-2 border-t border-border pt-3">
          <h4 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Source</h4>
          <div className="space-y-1">
            <label className="text-xs font-medium text-muted-foreground">Input node</label>
            <select
              data-testid="transform-source-select"
              value={
                (node.data.config.source as { nodeType?: string; label?: string } | undefined)?.label
                  ? `${(node.data.config.source as { nodeType?: string; label?: string }).nodeType}:${(node.data.config.source as { nodeType?: string; label?: string }).label}`
                  : ""
              }
              onChange={(e) => {
                const separatorIndex = e.target.value.indexOf(":");
                if (separatorIndex === -1) {
                  setConfigField("source", null);
                  return;
                }
                setConfigField("source", {
                  nodeType: e.target.value.slice(0, separatorIndex),
                  label: e.target.value.slice(separatorIndex + 1),
                });
              }}
              className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
            >
              <option value="">
                {connectedSourceNodes.length === 0 ? "Connect an upstream node first" : "— select a node —"}
              </option>
              {connectedSourceNodes.map((n) => (
                <option key={n.id} value={`${n.nodeType}:${n.label}`}>
                  {n.label} ({NODE_TYPE_LABELS[n.nodeType]})
                </option>
              ))}
            </select>
            <p className="text-xs text-muted-foreground">
              Reads this connected node&apos;s output. Only nodes linked to this one by an edge and carrying a label
              are offered.
            </p>
          </div>
          {(node.data.config.source as { nodeType?: string } | undefined)?.nodeType === "get_answer" && (
            <div className="space-y-1">
              <label className="text-xs font-medium text-muted-foreground">List field (Get Answer)</label>
              <Input
                data-testid="transform-source-items-key"
                placeholder="e.g. tables"
                value={(node.data.config.source as { itemsKey?: string } | undefined)?.itemsKey || ""}
                onChange={(e) =>
                  setConfigField("source", {
                    ...(node.data.config.source as object),
                    itemsKey: e.target.value,
                  })
                }
              />
              <p className="text-xs text-muted-foreground">
                Which array field of the Get Answer&apos;s answer to read (its Answer Expected Structure).
              </p>
            </div>
          )}
        </div>
      )}
      {node.data.nodeType === "filter_relevant_items" && (
        <div data-testid="filter-relevant-items" className="space-y-2 border-t border-border pt-3">
          <h4 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Keyword Filter</h4>
          <div className="space-y-1">
            <label className="text-xs font-medium text-muted-foreground">Keywords (comma-separated)</label>
            <Input
              data-testid="filter-keywords"
              placeholder="sales, revenue, orders"
              value={filterKeywordsText}
              onChange={(e) => setFilterKeywordsText(e.target.value)}
              onBlur={applyFilterKeywords}
            />
          </div>
          <div className="grid grid-cols-2 gap-2">
            <div className="space-y-1">
              <label className="text-xs font-medium text-muted-foreground">Match</label>
              <Select
                data-testid="filter-match"
                value={(node.data.config.match as string) || "any"}
                onChange={(e) => setConfigField("match", e.target.value)}
              >
                <option value="any">Any keyword</option>
                <option value="all">All keywords</option>
              </Select>
            </div>
            <label className="flex items-end gap-2 pb-1.5 text-xs text-muted-foreground">
              <Checkbox
                data-testid="filter-case-sensitive"
                checked={Boolean(node.data.config.case_sensitive)}
                onChange={(e) => setConfigField("case_sensitive", e.target.checked)}
              />
              Case sensitive
            </label>
          </div>
          <p className="text-xs text-muted-foreground">
            Keeps only the items whose text matches the keyword rule (deterministic, no LLM). With no keywords, every
            item passes through. The kept list is referenceable downstream like a Variable.
          </p>
        </div>
      )}
      {node.data.nodeType === "chunk_input" && (
        <div data-testid="chunk-input" className="space-y-2 border-t border-border pt-3">
          <h4 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Chunking</h4>
          <div className="grid grid-cols-2 gap-2">
            <div className="space-y-1">
              <label className="text-xs font-medium text-muted-foreground">Chunk size (chars)</label>
              <Input
                data-testid="chunk-size"
                type="number"
                min={1}
                max={20000}
                value={(node.data.config.chunk_size as number) ?? 2000}
                onChange={(e) => setConfigField("chunk_size", e.target.value ? Number(e.target.value) : null)}
              />
            </div>
            <div className="space-y-1">
              <label className="text-xs font-medium text-muted-foreground">Overlap (chars)</label>
              <Input
                data-testid="chunk-overlap"
                type="number"
                min={0}
                value={(node.data.config.overlap as number) ?? 0}
                onChange={(e) => setConfigField("overlap", e.target.value ? Number(e.target.value) : 0)}
              />
            </div>
          </div>
          <p className="text-xs text-muted-foreground">
            Splits the source text into chunks of the given size (overlap steps back between chunks). The chunks are
            referenceable downstream like a Variable. Feeding a ForEach directly from these chunks is a planned
            follow-up.
          </p>
        </div>
      )}
      {node.data.nodeType === "http_tool" && (
        <div data-testid="http-tool" className="space-y-2 border-t border-border pt-3">
          <h4 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">HTTP Request</h4>
          <div className="grid grid-cols-[7rem_1fr] gap-2">
            <div className="space-y-1">
              <label className="text-xs font-medium text-muted-foreground">Method</label>
              <Select
                data-testid="http-tool-method"
                value={(node.data.config.method as string) || "GET"}
                onChange={(e) => setConfigField("method", e.target.value)}
              >
                {["GET", "POST", "PUT", "PATCH", "DELETE"].map((m) => (
                  <option key={m} value={m}>
                    {m}
                  </option>
                ))}
              </Select>
            </div>
            <div className="space-y-1">
              <label className="text-xs font-medium text-muted-foreground">URL</label>
              <Input
                data-testid="http-tool-url"
                placeholder="https://api.example.com/v1/resource"
                value={(node.data.config.url as string) || ""}
                onChange={(e) => setConfigField("url", e.target.value)}
              />
            </div>
          </div>
          <div className="space-y-1">
            <label className="text-xs font-medium text-muted-foreground">Headers (JSON object)</label>
            <textarea
              data-testid="http-tool-headers"
              rows={3}
              placeholder={'{\n  "Authorization": "Bearer …"\n}'}
              value={httpHeadersText}
              onChange={(e) => setHttpHeadersText(e.target.value)}
              onBlur={applyHttpHeaders}
              className="w-full rounded-lg border border-border bg-background px-2 py-1.5 font-mono text-xs text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
            />
            {httpHeadersError && <p className="text-xs text-error">{httpHeadersError}</p>}
          </div>
          <div className="space-y-1">
            <label className="text-xs font-medium text-muted-foreground">Body</label>
            <textarea
              data-testid="http-tool-body"
              rows={3}
              placeholder="Request body (sent for POST/PUT/PATCH)"
              value={(node.data.config.body as string) || ""}
              onChange={(e) => setConfigField("body", e.target.value)}
              className="w-full rounded-lg border border-border bg-background px-2 py-1.5 font-mono text-xs text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
            />
          </div>
          <div className="grid grid-cols-2 gap-2">
            <div className="space-y-1">
              <label className="text-xs font-medium text-muted-foreground">Response Path (optional)</label>
              <Input
                data-testid="http-tool-response-path"
                placeholder="data"
                value={(node.data.config.response_path as string) || ""}
                onChange={(e) => setConfigField("response_path", e.target.value)}
              />
            </div>
            <div className="space-y-1">
              <label className="text-xs font-medium text-muted-foreground">Timeout (s)</label>
              <Input
                data-testid="http-tool-timeout"
                type="number"
                min={1}
                max={30}
                value={(node.data.config.timeout as number) ?? 10}
                onChange={(e) => setConfigField("timeout", e.target.value ? Number(e.target.value) : null)}
              />
            </div>
          </div>
          <p className="text-xs text-muted-foreground">
            Calls an external API — its response body becomes this node&apos;s output, referenceable downstream like a
            Variable. A single top-level JSON key in Response Path narrows the body to that value. Only public hosts are
            reachable: private, loopback and internal addresses are blocked, and redirects are not followed.
          </p>
          <p className="text-xs text-muted-foreground">
            For credentials, use <code className="rounded bg-muted px-1">{"{{secrets.NAME}}"}</code> in the URL, headers
            or body instead of pasting a token here — manage them in the <span className="font-medium">Secrets</span>{" "}
            panel (encrypted, never stored in this node).
          </p>
        </div>
      )}
      {node.data.nodeType === "repeat_until" && (
        <div data-testid="repeat-until" className="space-y-2 border-t border-border pt-3">
          <h4 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Repeat Condition</h4>
          {!repeatTailNode ? (
            <p className="text-xs text-muted-foreground">
              Draw a &quot;Loop body&quot; edge from the last node inside this loop back to this Repeat Until. That
              node&apos;s answer is what the condition below is checked against.
            </p>
          ) : (
            <div className="space-y-1">
              <label className="text-xs font-medium text-muted-foreground">Get Answer Action Label (static)</label>
              <Input
                data-testid="repeat-until-tail-label"
                value={repeatTailNode.data.label || NODE_TYPE_LABELS[repeatTailNode.data.nodeType]}
                readOnly
                className="bg-muted/40 text-muted-foreground"
              />
              {repeatTailNode.data.nodeType !== "get_answer" && (
                <p className="text-xs text-error">
                  The loop body edge must start at a Get Answer node — its Response Value is the only thing a
                  condition can be checked against. This loop won&apos;t run until that&apos;s fixed.
                </p>
              )}
            </div>
          )}
          <div className="space-y-1">
            <label className="text-xs font-medium text-muted-foreground">Condition</label>
            <Select
              data-testid="repeat-condition-operator"
              value={repeatConditionOperator}
              onChange={(e) => updateRepeatCondition({ operator: e.target.value as SuccessConditionOperator })}
            >
              {GET_ANSWER_SUCCESS_CONDITION_OPERATORS.map((op) => (
                <option key={op} value={op}>
                  {SUCCESS_CONDITION_OPERATOR_LABELS[op]}
                </option>
              ))}
            </Select>
          </div>
          <div className="space-y-1">
            <label className="text-xs font-medium text-muted-foreground">Value</label>
            <Input
              data-testid="repeat-condition-value"
              value={repeatConditionValue}
              onChange={(e) => updateRepeatCondition({ value: e.target.value })}
            />
          </div>
          <div className="space-y-1">
            <label className="text-xs font-medium text-muted-foreground">Max Iterations</label>
            <Input
              data-testid="repeat-until-max-iterations"
              type="number"
              min={1}
              max={REPEAT_UNTIL_HARD_MAX_ITERATIONS}
              value={maxIterations}
              onChange={(e) => updateMaxIterations(e.target.value)}
            />
            <p className="text-xs text-muted-foreground">
              A hard cap, never optional — if the condition still isn&apos;t met after this many passes the run stops
              and fails, rather than looping forever.
            </p>
          </div>
        </div>
      )}
      {node.data.nodeType === "for_each" && (
        <div data-testid="loop-items" className="space-y-2 border-t border-border pt-3">
          <h4 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Loop Items</h4>
          {!loopItemsSourceNode ? (
            <p className="text-xs text-muted-foreground">
              Connect this loop to a Get Answer node — directly, or via an If node wrapping one — to select which
              list it iterates over.
            </p>
          ) : (
            <div className="space-y-1">
              <label className="text-xs font-medium text-muted-foreground">List field</label>
              <Select
                data-testid="loop-items-select"
                value={selectedLoopItemsKey}
                onChange={(e) => updateLoopItems(e.target.value)}
              >
                <option value="">{loopItemsArrayKeys.length === 0 ? "No list fields yet" : "Select a field…"}</option>
                {loopItemsArrayKeys.map((key) => (
                  <option key={key} value={key}>
                    {key}
                  </option>
                ))}
              </Select>
              <p className="text-xs text-muted-foreground">
                From {loopItemsSourceNode.data.label || NODE_TYPE_LABELS.get_answer}&apos;s Answer Expected Structure
                — only array-valued fields.
              </p>
            </div>
          )}
          <div className="space-y-1">
            <label className="text-xs font-medium text-muted-foreground">Max Parallel Executions</label>
            <Input
              data-testid="for-each-max-parallel-executions"
              type="number"
              min={1}
              max={FOR_EACH_HARD_MAX_PARALLEL_EXECUTIONS}
              value={maxParallelExecutions}
              onChange={(e) => updateMaxParallelExecutions(e.target.value)}
            />
            <p className="text-xs text-muted-foreground">
              {`How many of this loop's real iterations run at once, 1–${FOR_EACH_HARD_MAX_PARALLEL_EXECUTIONS} (default ${FOR_EACH_DEFAULT_MAX_PARALLEL_EXECUTIONS}) — instead of one at a time.`}
            </p>
          </div>
        </div>
      )}
      {node.data.nodeType === "json_extraction" && (
        <div data-testid="extract-attribute" className="space-y-2 border-t border-border pt-3">
          <h4 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Attribute to Extract</h4>
          {!extractAttributeForEachParent ? (
            <p className="text-xs text-muted-foreground">
              Place this node inside a ForEach loop to select which attribute of each iteration&apos;s item it extracts.
            </p>
          ) : !extractAttributeLoopItemsKey ? (
            <p className="text-xs text-muted-foreground">
              This ForEach loop has no Loop Items field selected yet — pick one on the ForEach node first.
            </p>
          ) : extractAttributeKeys.length === 0 ? (
            <p className="text-xs text-muted-foreground">
              This loop&apos;s items aren&apos;t a list of objects, so there are no per-item attributes to extract.
            </p>
          ) : (
            <div className="space-y-1">
              <label className="text-xs font-medium text-muted-foreground">Attribute</label>
              <Select
                data-testid="extract-attribute-select"
                value={selectedExtractAttributeKey}
                onChange={(e) => updateExtractAttribute(e.target.value)}
              >
                <option value="">Select an attribute…</option>
                {extractAttributeKeys.map((key) => (
                  <option key={key} value={key}>
                    {key}
                  </option>
                ))}
              </Select>
              <p className="text-xs text-muted-foreground">
                From each item of {extractAttributeForEachParent.data.label || NODE_TYPE_LABELS.for_each}&apos;s Loop
                Items.
              </p>
            </div>
          )}
        </div>
      )}
      {showRetryPolicy && (
        <div data-testid="retry-policy" className="space-y-2 border-t border-border pt-3">
          <label className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
            <input
              type="checkbox"
              data-testid="retry-policy-enabled"
              checked={retryEnabled}
              onChange={(e) => setRetryEnabled(e.target.checked)}
            />
            Retry on failure
          </label>
          {retryEnabled && (
            <>
              <div className="space-y-1">
                <label className="text-xs font-medium text-muted-foreground">Max attempts</label>
                <Input
                  data-testid="retry-policy-max-attempts"
                  type="number"
                  min={2}
                  max={RETRY_POLICY_HARD_MAX_ATTEMPTS}
                  value={retryMaxAttempts}
                  onChange={(e) => {
                    const parsed = Number.parseInt(e.target.value, 10);
                    const clamped = Number.isFinite(parsed)
                      ? Math.min(RETRY_POLICY_HARD_MAX_ATTEMPTS, Math.max(2, parsed))
                      : RETRY_POLICY_DEFAULT_MAX_ATTEMPTS;
                    updateRetryPolicy({ max_attempts: clamped });
                  }}
                />
              </div>
              <div className="space-y-1">
                <label className="text-xs font-medium text-muted-foreground">Backoff (seconds)</label>
                <Input
                  data-testid="retry-policy-backoff"
                  type="number"
                  min={0}
                  step={0.5}
                  value={retryBackoff}
                  onChange={(e) => {
                    const parsed = Number.parseFloat(e.target.value);
                    updateRetryPolicy({ backoff_seconds: Number.isFinite(parsed) && parsed >= 0 ? parsed : 0 });
                  }}
                />
              </div>
              <p className="text-xs text-muted-foreground">
                Only a transient error that interrupts the node is retried — a real answer, even a failed one, is a
                result, not something to retry. The first try counts toward the attempts.
              </p>
            </>
          )}
        </div>
      )}
      <div className="space-y-1">
        <label className="text-xs font-medium text-muted-foreground">
          Config (JSON
          {CONTAINER_NODE_TYPES.has(node.data.nodeType)
            ? " — width/height also set by dragging the box's resize handles"
            : ", node-type-specific"}
          )
        </label>
        <div className="relative">
          <textarea
            rows={8}
            value={configText}
            onChange={(e) => setConfigText(e.target.value)}
            onBlur={applyConfig}
            className="w-full rounded-lg border border-border bg-background px-2 py-1.5 pb-8 font-mono text-xs text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
          />
          {showAiAssist && (
            <button
              type="button"
              data-testid="config-ai-assist-toggle"
              aria-label="Chat with AI to draft this config"
              title="Chat with AI to draft this config"
              onClick={() => setAiAssistOpen((v) => !v)}
              className="absolute bottom-2 right-2 flex h-6 w-6 items-center justify-center rounded-full border border-border bg-background text-primary shadow-sm hover:bg-muted"
            >
              <ChatIcon />
            </button>
          )}
        </div>
        {configError && <p className="text-xs text-error">{configError}</p>}
      </div>
      {showAiAssist && aiAssistOpen && (
        <ConfigAiAssistPopover
          workflowId={workflowId}
          nodeType={node.data.nodeType}
          currentConfig={node.data.config}
          onAccept={acceptAiProposal}
          onClose={() => setAiAssistOpen(false)}
        />
      )}
    </div>
  );
}

function ChatIcon() {
  return (
    <svg width="13" height="13" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <path
        d="M2 3.5A1.5 1.5 0 0 1 3.5 2h9A1.5 1.5 0 0 1 14 3.5v6A1.5 1.5 0 0 1 12.5 11H7l-3 2.5V11H3.5A1.5 1.5 0 0 1 2 9.5v-6Z"
        stroke="currentColor"
        strokeWidth="1.2"
        strokeLinejoin="round"
      />
    </svg>
  );
}

// Single-shot "chat with AI" popover for the inspector's Config (JSON)
// section (AGENT_BUILDER.md's ACTIONS-only affordance). Fixed-position rather than absolutely positioned inside
// the inspector aside, since the aside scrolls (overflow-y-auto) and would
// clip a popover that escapes its own box — floats over the canvas, docked
// just left of the aside, instead.
function ConfigAiAssistPopover({
  workflowId,
  nodeType,
  currentConfig,
  onAccept,
  onClose,
}: {
  workflowId: number;
  nodeType: WorkflowNodeType;
  currentConfig: Record<string, unknown>;
  onAccept: (config: Record<string, unknown>) => void;
  onClose: () => void;
}) {
  const suggest = useSuggestNodeConfig(workflowId);
  const [prompt, setPrompt] = useState("");
  const [proposal, setProposal] = useState<Record<string, unknown> | null>(null);

  const handleGenerate = async () => {
    const trimmed = prompt.trim();
    if (!trimmed) return;
    setProposal(null);
    try {
      const result = await suggest.mutateAsync({ node_type: nodeType, config: currentConfig, prompt: trimmed });
      setProposal(result.config);
    } catch {
      // Surfaced below via suggest.error — nothing else to do here.
    }
  };

  return (
    <div
      role="dialog"
      aria-label="Chat with AI"
      data-testid="config-ai-assist-popover"
      className="fixed top-1/2 right-[19rem] z-50 w-80 -translate-y-1/2 space-y-2 rounded-lg border border-border bg-background/95 p-3 shadow-lg backdrop-blur"
    >
      <div className="flex items-center justify-between">
        <h4 className="text-sm font-semibold text-foreground">Chat with AI</h4>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close"
          className="text-xs text-muted-foreground hover:text-foreground"
        >
          ✕
        </button>
      </div>
      <p className="text-xs text-muted-foreground">
        Describe what this node should do — AI will propose a Config (JSON).
      </p>
      <textarea
        rows={3}
        value={prompt}
        onChange={(e) => setPrompt(e.target.value)}
        placeholder="e.g. Ask for the customer's total lifetime spend"
        className="w-full rounded-lg border border-border bg-background px-2 py-1.5 text-xs text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
      />
      <Button onClick={handleGenerate} disabled={!prompt.trim() || suggest.isPending} className="w-full">
        {suggest.isPending ? "Generating…" : "Generate"}
      </Button>
      {suggest.isError && (
        <p className="text-xs text-error">
          {suggest.error instanceof Error ? suggest.error.message : "Failed to generate a proposal."}
        </p>
      )}
      {proposal && (
        <div className="space-y-2">
          <label className="text-xs font-medium text-muted-foreground">Proposed config</label>
          <pre className="modern-scrollbar max-h-40 overflow-auto rounded-lg border border-border bg-muted/40 p-2 font-mono text-xs text-foreground">
            {JSON.stringify(proposal, null, 2)}
          </pre>
          <div className="flex gap-2">
            <Button data-testid="config-ai-assist-accept" onClick={() => onAccept(proposal)} className="flex-1">
              Accept
            </Button>
            <Button variant="secondary" onClick={() => setProposal(null)} className="flex-1">
              Discard
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}

// Get Answer's own "chat with AI" popover (separate from the generic
// Config (JSON) one above), scoped to drafting just
// the Answer Expected Structure's sample JSON — a separate backend
// endpoint/prompt (suggest_answer_structure), not a reuse of the generic
// one with the structure swapped in as "config", since that would still
// frame the request to the LLM as "draft this node's whole config" and
// invite unrelated fields. Same fixed-position-over-the-canvas convention
// as ConfigAiAssistPopover, for the same reason (the aside scrolls).
function AnswerStructureAiAssistPopover({
  workflowId,
  currentStructure,
  onAccept,
  onClose,
}: {
  workflowId: number;
  currentStructure: Record<string, unknown>;
  onAccept: (structure: Record<string, unknown>) => void;
  onClose: () => void;
}) {
  const suggest = useSuggestAnswerStructure(workflowId);
  const [prompt, setPrompt] = useState("");
  const [proposal, setProposal] = useState<Record<string, unknown> | null>(null);

  const handleGenerate = async () => {
    const trimmed = prompt.trim();
    if (!trimmed) return;
    setProposal(null);
    try {
      const result = await suggest.mutateAsync({ structure: currentStructure, prompt: trimmed });
      setProposal(result.structure);
    } catch {
      // Surfaced below via suggest.error — nothing else to do here.
    }
  };

  return (
    <div
      role="dialog"
      aria-label="Chat with AI"
      data-testid="structure-ai-assist-popover"
      className="fixed top-1/2 right-[19rem] z-50 w-80 -translate-y-1/2 space-y-2 rounded-lg border border-border bg-background/95 p-3 shadow-lg backdrop-blur"
    >
      <div className="flex items-center justify-between">
        <h4 className="text-sm font-semibold text-foreground">Chat with AI</h4>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close"
          className="text-xs text-muted-foreground hover:text-foreground"
        >
          ✕
        </button>
      </div>
      <p className="text-xs text-muted-foreground">
        Describe what the answer should look like — AI will propose a Structure (JSON).
      </p>
      <textarea
        rows={3}
        value={prompt}
        onChange={(e) => setPrompt(e.target.value)}
        placeholder="e.g. Total revenue and currency"
        className="w-full rounded-lg border border-border bg-background px-2 py-1.5 text-xs text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
      />
      <Button onClick={handleGenerate} disabled={!prompt.trim() || suggest.isPending} className="w-full">
        {suggest.isPending ? "Generating…" : "Generate"}
      </Button>
      {suggest.isError && (
        <p className="text-xs text-error">
          {suggest.error instanceof Error ? suggest.error.message : "Failed to generate a proposal."}
        </p>
      )}
      {proposal && (
        <div className="space-y-2">
          <label className="text-xs font-medium text-muted-foreground">Proposed structure</label>
          <pre className="modern-scrollbar max-h-40 overflow-auto rounded-lg border border-border bg-muted/40 p-2 font-mono text-xs text-foreground">
            {JSON.stringify(proposal, null, 2)}
          </pre>
          <div className="flex gap-2">
            <Button data-testid="structure-ai-assist-accept" onClick={() => onAccept(proposal)} className="flex-1">
              Accept
            </Button>
            <Button variant="secondary" onClick={() => setProposal(null)} className="flex-1">
              Discard
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}

// condition_true/condition_false only ever mean anything when they're an
// If node's own two outgoing edges (metConditionEdgeIds in
// workflow-execution-view.tsx — the Executor's If-branch highlighting —
// resolves the taken branch by filtering strictly on `source === ifNode.id`,
// never by edge type alone). Without this guardrail (e.g. an edge drawn
// from an If's own nested Get Answer child instead of the If box itself,
// which the Executor correctly treats as unconditional data flow — not the
// branch-gated edge its position on the canvas suggests), nothing would stop
// picking Condition true/false on an edge that could never actually be
// interpreted as one — a silently non-functional branch. Restricting the
// dropdown to only offer those two options when the edge's source really is
// an if_condition node surfaces the mistake at wire-time instead of only in
// the Executor later, same "reject the invalid connection structurally"
// posture typed ports already use (AGENT_BUILDER.md). An edge that
// already carries one of these two types from before this guardrail existed
// still shows its current value (so the dropdown never silently hides what's
// actually saved) — it just can't be *picked* again for a non-If-sourced
// edge going forward.
const CONDITION_EDGE_TYPES = new Set<WorkflowEdgeType>(["condition_true", "condition_false"]);

function EdgeInspector({
  edge,
  sourceIsIfCondition,
  isBackEdgeShape,
  onChangeType,
  onDelete,
}: {
  edge: Edge<EdgeData>;
  sourceIsIfCondition: boolean;
  // Whether this edge has the one shape "Loop body" is meaningful for — a
  // node inside a Repeat Until pointing back at that same Repeat Until
  // (isRepeatUntilBackEdge). Same wire-time-surfacing idea as
  // sourceIsIfCondition above, except the server now *rejects* the save
  // outright for any other loop_body edge, so this warning matters more.
  isBackEdgeShape: boolean;
  onChangeType: (edgeType: WorkflowEdgeType) => void;
  onDelete: () => void;
}) {
  const currentType = edge.data?.edgeType ?? "default";
  const options = (Object.entries(EDGE_TYPE_LABELS) as [WorkflowEdgeType, string][]).filter(([value]) => {
    if (CONDITION_EDGE_TYPES.has(value)) return sourceIsIfCondition || value === currentType;
    if (value === "loop_body") return isBackEdgeShape || value === currentType;
    return true;
  });
  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-sm font-semibold text-foreground">Edge</h3>
        <button type="button" onClick={onDelete} className="shrink-0 text-xs text-error hover:underline">
          Delete edge
        </button>
      </div>
      <div className="space-y-1">
        <label className="text-xs font-medium text-muted-foreground">Type</label>
        <Select
          data-testid="edge-type-select"
          value={currentType}
          onChange={(e) => onChangeType(e.target.value as WorkflowEdgeType)}
        >
          {options.map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </Select>
        {!sourceIsIfCondition && CONDITION_EDGE_TYPES.has(currentType) && (
          <p className="text-xs text-warning">
            This edge isn&apos;t drawn from an If node&apos;s own box, so &quot;{EDGE_TYPE_LABELS[currentType]}&quot; is never
            actually interpreted as a branch — it behaves like a Default edge. Redraw it from the If box to fix.
          </p>
        )}
        {currentType === "loop_body" && !isBackEdgeShape && (
          <p className="text-xs text-error">
            A &quot;Loop body&quot; edge may only run from a node inside a Repeat Until back to that same Repeat Until.
            Saving this workflow will be refused until it&apos;s redrawn or changed to another type.
          </p>
        )}
      </div>
    </div>
  );
}
