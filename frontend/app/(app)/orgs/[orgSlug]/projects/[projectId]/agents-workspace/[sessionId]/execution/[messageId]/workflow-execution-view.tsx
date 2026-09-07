"use client";

import { Background, MiniMap, ReactFlow, type Edge, type Node } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import Link from "next/link";
import { useState } from "react";
import { useCatalogDataExport, useCatalogDataExportsForGroups } from "@/hooks/useCatalog";
import { useWorkflowGraph } from "@/hooks/useAgentsStudio";
import {
  useChatSession,
  useExecuteQueryResult,
  useExecuteQueryResults,
  useExecuteQueryResultsAtIterations,
  useGetAnswerResults,
  useGetAnswerResultsAtIterations,
} from "@/hooks/useAgentsWorkspace";
import { catalogFilterFieldGroup, filterCatalogRecordsById } from "@/lib/utils/catalogFilter";
import {
  CATALOG_DATA_GROUP_LABELS,
  NODE_TYPE_LABELS,
  type CatalogDataFilter,
  type CatalogDataGroup,
  type ExtractAttributeSelection,
  type IncrementValueStep,
  type LoopItemsSelection,
  type ResponseValueSelection,
  type SuccessCondition,
  type SuccessConditionOperator,
} from "@/types/agentsStudio";

// Re-exported for existing importers (this file's own test suite) — the
// implementations now live in lib/utils/catalogFilter.ts so
// app/catalog-data/page.tsx (a Server Component) can call them too, see that
// module's own comment for why.
export { catalogFilterFieldGroup, filterCatalogRecordsById };
import {
  findConnectedJsonExtraction,
  findEnclosingForEach,
  findLoopItemsSourceNode,
  graphToFlow,
  nodeTypes,
  type EdgeData,
  type NodeData,
} from "../../../../agents-studio/[workflowId]/workflow-canvas";

// Mirrors the operator set defined for Success Condition (types/agentsStudio.ts):
// GET_ANSWER's four (equals/contains/starts_with/ends_with) compare as
// strings; EXECUTE_QUERY additionally allows gte/lte/lt/gt, handled here too
// even though an If node wrapping Execute Query is never evaluated today (no
// query execution engine exists yet) — keeps this function correct for the
// full type rather than silently assuming only the Get Answer subset.
export function evaluateSuccessConditionOperator(operator: SuccessConditionOperator, actual: unknown, expected: string): boolean {
  if (operator === "gte" || operator === "lte" || operator === "lt" || operator === "gt") {
    const actualNum = typeof actual === "number" ? actual : Number(actual);
    const expectedNum = Number(expected);
    if (Number.isNaN(actualNum) || Number.isNaN(expectedNum)) return false;
    if (operator === "gte") return actualNum >= expectedNum;
    if (operator === "lte") return actualNum <= expectedNum;
    if (operator === "lt") return actualNum < expectedNum;
    return actualNum > expectedNum;
  }
  const actualStr = String(actual);
  if (operator === "equals") return actualStr === expected;
  if (operator === "contains") return actualStr.includes(expected);
  if (operator === "starts_with") return actualStr.startsWith(expected);
  return actualStr.endsWith(expected); // ends_with
}

// Which branch (condition_true/condition_false) an If node's Success
// Condition actually took for this message — evaluated against its Get
// Answer child's *real, executed* answer at the key that child's own
// "Response Value" field points to, never the static sample value snapshotted
// into that field at config time. Returns null when it can't be evaluated:
// the child hasn't run for this message yet (or isn't a Get Answer node at
// all — an Execute Query child never runs, so its If node is never
// evaluable), no Response Value key is configured, or no Success Condition
// is configured.
export function evaluateIfCondition(
  ifNode: Node<NodeData>,
  childNode: Node<NodeData> | undefined,
  childAnswer: Record<string, unknown> | null | undefined
): boolean | null {
  if (!childNode || childNode.data.nodeType !== "get_answer") return null;
  if (!childAnswer) return null;
  const responseValue = childNode.data.config.response_value as Partial<ResponseValueSelection> | undefined;
  if (!responseValue?.key) return null;
  const successCondition = ifNode.data.config.success_condition as Partial<SuccessCondition> | undefined;
  if (!successCondition?.operator || successCondition.value === undefined) return null;
  if (!(responseValue.key in childAnswer)) return null;
  return evaluateSuccessConditionOperator(successCondition.operator, childAnswer[responseValue.key], successCondition.value);
}

// The set of edge ids representing the branch actually taken, across every
// If node in the graph that has an evaluable Get Answer child — highlighted
// green in the canvas below.
export function metConditionEdgeIds(
  nodes: Node<NodeData>[],
  edges: Edge<EdgeData>[],
  answersByChildId: Map<string, Record<string, unknown> | null | undefined>
): Set<string> {
  const met = new Set<string>();
  for (const ifNode of nodes) {
    if (ifNode.data.nodeType !== "if_condition") continue;
    const childNode = nodes.find((n) => n.parentId === ifNode.id);
    const conditionMet = evaluateIfCondition(ifNode, childNode, childNode && answersByChildId.get(childNode.id));
    if (conditionMet === null) continue;
    const targetEdgeType = conditionMet ? "condition_true" : "condition_false";
    const takenEdge = edges.find((e) => e.source === ifNode.id && e.data?.edgeType === targetEdgeType);
    if (takenEdge) met.add(takenEdge.id);
  }
  return met;
}

// A ForEach's real, executed items — the array
// at the ForEach's own config.loop_items.key, read from its resolved source
// Get Answer node's *real cached answer* for this message, never the sample
// structure the Studio dropdown was built from. Returns null when
// unresolvable: no Loop Items key configured, no source node found (see
// findLoopItemsSourceNode), no real answer yet for that source, or the key
// isn't present/isn't an array in that real answer.
export function resolveLoopItemsArray(
  forEachNode: Node<NodeData>,
  nodes: Node<NodeData>[],
  edges: Edge<EdgeData>[],
  answersByGetAnswerId: Map<string, Record<string, unknown> | null | undefined>
): unknown[] | null {
  const loopItems = forEachNode.data.config.loop_items as Partial<LoopItemsSelection> | undefined;
  if (!loopItems?.key) return null;
  const sourceNode = findLoopItemsSourceNode(forEachNode, nodes, edges);
  if (!sourceNode) return null;
  const answer = answersByGetAnswerId.get(sourceNode.id);
  if (!answer) return null;
  const value = answer[loopItems.key];
  return Array.isArray(value) ? value : null;
}

// The real value a JSON Extraction node (nested inside a ForEach — possibly
// through one or more intervening Group containers, findEnclosingForEach)
// extracts for one specific loop iteration — item[extract_attribute.key]
// from that ForEach's resolveLoopItemsArray() at `iterationIndex`. Takes the
// already-resolved enclosing ForEach node directly (callers use
// findEnclosingForEach to find it) rather than re-deriving it here, so this
// stays a pure function of its inputs. Returns undefined (never a real JSON
// value) when unresolvable for any reason: no enclosing ForEach, no resolved
// items, the iteration index is out of range, no attribute configured, the
// item at that index isn't an object, or that attribute simply isn't
// present on this particular item.
export function resolveExtractedValue(
  jsonExtractionNode: Node<NodeData>,
  parentForEachNode: Node<NodeData> | undefined,
  nodes: Node<NodeData>[],
  edges: Edge<EdgeData>[],
  answersByGetAnswerId: Map<string, Record<string, unknown> | null | undefined>,
  iterationIndex: number
): unknown {
  if (!parentForEachNode || parentForEachNode.data.nodeType !== "for_each") return undefined;
  const items = resolveLoopItemsArray(parentForEachNode, nodes, edges, answersByGetAnswerId);
  if (!items || iterationIndex < 0 || iterationIndex >= items.length) return undefined;
  const extractAttribute = jsonExtractionNode.data.config.extract_attribute as Partial<ExtractAttributeSelection> | undefined;
  if (!extractAttribute?.key) return undefined;
  const item = items[iterationIndex];
  if (item === null || typeof item !== "object" || Array.isArray(item)) return undefined;
  return (item as Record<string, unknown>)[extractAttribute.key];
}

// Catalog Data's real catalog-export content across its whole configured set
// of `catalogGroups`, narrowed down by that node's own Filter at a *given*
// iterationIndex (the node's *whole* configured content, used by
// Incremental Variables) — mirrors get_answer_runner.py's own
// _resolve_catalog_data_content exactly, reused by Incremental Variables'
// Executor preview below to compute *every* iteration's own filtered
// content, unlike resolveCatalogFilterComparisonArray above which only ever
// resolves "the currently selected iteration" for the inline "Filtered
// results" section. Filter only actually narrows the content down when its
// own configured field belongs to one of `catalogGroups` (Tenth step's
// rule) — otherwise (or with Filter disabled) returns the same unfiltered
// export regardless of iterationIndex, which is exactly correct: a Catalog
// Data node with no per-iteration Filter genuinely has no per-iteration
// variation to begin with.
export function resolveCatalogDataContentAtIteration(
  catalogNode: Node<NodeData>,
  catalogGroups: CatalogDataGroup[],
  catalogExport: Record<string, unknown> | undefined,
  nodes: Node<NodeData>[],
  edges: Edge<EdgeData>[],
  answersByGetAnswerId: Map<string, Record<string, unknown> | null | undefined>,
  iterationIndex: number
): unknown {
  const filter = catalogNode.data.config.filter as Partial<CatalogDataFilter> | undefined;
  if (!filter?.enabled || !filter.field || !filter.operator) {
    return catalogExport;
  }
  const filterGroup = catalogFilterFieldGroup(filter.field);
  const records = filterGroup ? catalogExport?.[filterGroup] : undefined;
  if (!filterGroup || !catalogGroups.includes(filterGroup) || !Array.isArray(records)) {
    return catalogExport;
  }
  const jsonExtractionNode = findConnectedJsonExtraction(catalogNode, nodes, edges);
  const parentForEach = jsonExtractionNode ? findEnclosingForEach(jsonExtractionNode, nodes) : null;
  if (!jsonExtractionNode || !parentForEach) {
    return catalogExport;
  }
  const comparisonArray = resolveExtractedValue(jsonExtractionNode, parentForEach, nodes, edges, answersByGetAnswerId, iterationIndex);
  if (!Array.isArray(comparisonArray)) {
    return catalogExport;
  }
  return { ...catalogExport, [filterGroup]: filterCatalogRecordsById(records as { id: number }[], comparisonArray, filter.operator, filter.field) };
}

function isRelatedItemStep(step: IncrementValueStep): step is Extract<IncrementValueStep, { type: "related_item" }> {
  return step.type === "related_item";
}

// One Increment Value Editor step's real, resolved contribution for one
// specific iteration — mirrors
// get_answer_runner.py's own _resolve_increment_value_step exactly. "Manual"
// is free text, same every iteration. "Related Item" is either the
// ForEach's own current loop item attribute (nodeType "for_each") or a Get
// Answer/Execute Query/Catalog Data node's real, whole value for this
// iteration — restricted to a node nested in this exact same ForEach (the
// "direct relation" restriction, no separate Source field to pick from
// anymore), resolved by (nodeType, label) like every cross-node reference in
// this app. Catalog Data always takes its whole configured content, via
// resolveCatalogDataContentAtIteration above. A dangling/unresolvable
// reference contributes nothing (undefined), same graceful-degradation
// posture as everything else here. `getAnswerValueByKey`/
// `executeQueryValueByKey` are keyed `${nodeId}:${iterationIndex}`, already
// extracted from whichever React Query results the caller fetched — this
// function itself does no fetching, staying a pure function of its inputs
// like every other resolve* helper in this file.
export function resolveIncrementValueStepAtIteration(
  step: IncrementValueStep,
  enclosingForEach: Node<NodeData>,
  currentLoopItem: unknown,
  nodes: Node<NodeData>[],
  edges: Edge<EdgeData>[],
  answersByGetAnswerId: Map<string, Record<string, unknown> | null | undefined>,
  getAnswerValueByKey: Map<string, unknown>,
  executeQueryValueByKey: Map<string, unknown>,
  catalogExportByNodeId: Map<string, { data: Record<string, unknown> | undefined; groups: CatalogDataGroup[] }>,
  iterationIndex: number
): string | undefined {
  if (step.type === "manual") return step.text;

  const refNode = nodes.find(
    (n) =>
      n.data.nodeType === step.nodeType &&
      n.data.label === step.nodeLabel &&
      (step.nodeType === "for_each"
        ? n.id === enclosingForEach.id
        : findEnclosingForEach(n, nodes)?.id === enclosingForEach.id)
  );
  if (!refNode) return undefined;

  if (step.nodeType === "for_each") {
    if (currentLoopItem === null || typeof currentLoopItem !== "object" || Array.isArray(currentLoopItem)) return undefined;
    const attribute = step.loopItemAttribute;
    if (!attribute || !(attribute in (currentLoopItem as Record<string, unknown>))) return undefined;
    const value = (currentLoopItem as Record<string, unknown>)[attribute];
    return typeof value === "string" ? value : JSON.stringify(value);
  }

  let value: unknown;
  if (step.nodeType === "get_answer") {
    value = getAnswerValueByKey.get(`${refNode.id}:${iterationIndex}`);
  } else if (step.nodeType === "execute_query") {
    value = executeQueryValueByKey.get(`${refNode.id}:${iterationIndex}`);
  } else {
    const entry = catalogExportByNodeId.get(refNode.id);
    if (!entry || entry.groups.length === 0) return undefined;
    value = resolveCatalogDataContentAtIteration(refNode, entry.groups, entry.data, nodes, edges, answersByGetAnswerId, iterationIndex);
  }
  if (value === undefined || value === null) return undefined;
  return typeof value === "string" ? value : JSON.stringify(value);
}

// Catalog Data's "Filter": the real array of ids
// its linked JSON Extraction node currently holds — item[extract_attribute.key]
// for whichever loop iteration is selected on that JSON Extraction's
// enclosing ForEach, same resolution the JSON Extraction node's own Content
// panel uses. Filtering by id (not name) only means anything against an
// array, so a non-array (or unresolvable) value means the filter can't run
// yet — returns null, same "not resolved" posture as every other Executor
// derivation in this app.
export function resolveCatalogFilterComparisonArray(
  catalogDataNode: Node<NodeData>,
  nodes: Node<NodeData>[],
  edges: Edge<EdgeData>[],
  answersByGetAnswerId: Map<string, Record<string, unknown> | null | undefined>,
  selectedIterationByForEach: Record<string, number>
): unknown[] | null {
  const filter = catalogDataNode.data.config.filter as Partial<CatalogDataFilter> | undefined;
  if (!filter?.enabled || !filter.field || !filter.operator) return null;
  const jsonExtractionNode = findConnectedJsonExtraction(catalogDataNode, nodes, edges);
  if (!jsonExtractionNode) return null;
  const parentForEach = findEnclosingForEach(jsonExtractionNode, nodes) ?? undefined;
  if (!parentForEach) return null;
  const selectedIndex = selectedIterationByForEach[parentForEach.id] ?? 0;
  const value = resolveExtractedValue(jsonExtractionNode, parentForEach, nodes, edges, answersByGetAnswerId, selectedIndex);
  return Array.isArray(value) ? value : null;
}

// A short, human-readable line for one matched real catalog record — "the
// real data of filtered elements (names, descriptions, etc.)" the Executor
// shows instead of bare ids. Only renders fields that actually exist on
// that group's export shape (e.g. tables' export has no description field).
export function summarizeCatalogRecord(group: CatalogDataGroup, record: Record<string, unknown>): string {
  if (group === "tables") {
    return `${record.schema_name}.${record.table_name}`;
  }
  if (group === "columns") {
    const description = typeof record.description === "string" && record.description ? ` — ${record.description}` : "";
    return `${record.name} (${record.data_type})${description}`;
  }
  if (group === "relations") {
    return `${record.from_table_name}.${record.from_column_name} → ${record.to_table_name}.${record.to_column_name}`;
  }
  return JSON.stringify(record);
}

// A Variable/Catalog Data node only has meaningful chat data once it's
// directly wired to the Prompt trigger by an edge — that's the only
// structural relationship that exists between top-level nodes today (no
// execution engine to trace real data flow through containers/branches yet).
function isAttachedToPrompt(nodeId: string, promptNodeId: string | undefined, edges: Edge<EdgeData>[]): boolean {
  if (!promptNodeId) return false;
  return edges.some(
    (e) => (e.source === promptNodeId && e.target === nodeId) || (e.target === promptNodeId && e.source === nodeId)
  );
}

// Which nodes actually had real data pass through them for this specific
// message — used to color every edge between two
// such nodes green below, not just an If's taken branch (metConditionEdgeIds
// above stays the authority for condition_true/condition_false edges
// specifically, since those need the *evaluated* condition, not just "did
// the child run"). A node counts as reached when: it's the Prompt trigger
// itself (the message always exists); a Variable/Catalog Data node directly
// attached to it (no LLM/DB call needed, same as their own "Content" panel);
// a top-level Get Answer/Execute Query node with a real, non-error cached
// result for this message; a ForEach whose Loop Items resolved to a real
// array; or a node nested inside a reached ForEach, possibly through Group
// containers (findEnclosingForEach) — edge-level coloring doesn't need to
// know *which* iteration, only that the loop itself ran.
export function computeReachedNodeIds(
  nodes: Node<NodeData>[],
  edges: Edge<EdgeData>[],
  promptNodeId: string | undefined,
  answersByGetAnswerId: Map<string, Record<string, unknown> | null | undefined>,
  executeQueryReachedIds: Set<string>
): Set<string> {
  const reached = new Set<string>();
  if (promptNodeId) reached.add(promptNodeId);

  for (const n of nodes) {
    if ((n.data.nodeType === "catalog_data" || n.data.nodeType === "custom_input") && isAttachedToPrompt(n.id, promptNodeId, edges)) {
      reached.add(n.id);
    }
    if (n.data.nodeType === "get_answer" && findEnclosingForEach(n, nodes) === null && answersByGetAnswerId.get(n.id)) {
      reached.add(n.id);
    }
    if (n.data.nodeType === "execute_query" && findEnclosingForEach(n, nodes) === null && executeQueryReachedIds.has(n.id)) {
      reached.add(n.id);
    }
  }

  for (const n of nodes) {
    if (n.data.nodeType === "for_each" && resolveLoopItemsArray(n, nodes, edges, answersByGetAnswerId) !== null) {
      reached.add(n.id);
    }
  }

  for (const n of nodes) {
    if (reached.has(n.id)) continue;
    const enclosing = findEnclosingForEach(n, nodes);
    if (enclosing && reached.has(enclosing.id)) reached.add(n.id);
  }

  for (const n of nodes) {
    if (reached.has(n.id) || n.data.nodeType !== "catalog_data") continue;
    const jsonExtractionNode = findConnectedJsonExtraction(n, nodes, edges);
    if (jsonExtractionNode && reached.has(jsonExtractionNode.id)) reached.add(n.id);
  }

  return reached;
}

// Every edge whose data actually flowed for this message — both endpoints
// reached (computeReachedNodeIds above), excluding condition_true/
// condition_false (metConditionEdgeIds decides those precisely, since a
// reached If child doesn't say *which* branch its condition took).
export function dataFlowEdgeIds(edges: Edge<EdgeData>[], reachedNodeIds: Set<string>): Set<string> {
  const flowed = new Set<string>();
  for (const e of edges) {
    if (e.data?.edgeType === "condition_true" || e.data?.edgeType === "condition_false") continue;
    if (reachedNodeIds.has(e.source) && reachedNodeIds.has(e.target)) flowed.add(e.id);
  }
  return flowed;
}

// Which node types react to a click and show a panel: the Prompt trigger itself, a Variable node
// attached to it whose sub-type is Prompt Input or Document, and a Catalog
// Data node attached to it. Everything else (other Variable sub-types,
// unattached nodes, containers, other ACTIONS/LOOPS) stays inert — there's
// no data yet to show for them until an execution engine exists.
//
// `get_answer` is an exception, as a node type with a *real* execution:
// it's always
// eligible, with no "attached to Prompt" requirement — a Get Answer node's
// own Prompt Builder steps already scope themselves to *its own* attached
// nodes (workflow-canvas.tsx's NodeInspector), so it doesn't need to be a
// Prompt neighbor itself for its result to make sense.
//
// `for_each`/`json_extraction` also have real (loop) execution: a ForEach is always eligible
// (same reasoning as Get Answer — its own Loop Items config already scopes
// itself), a JSON Extraction only when nested inside a ForEach — possibly
// through one or more intervening Group containers, findEnclosingForEach —
// the same structural requirement its Studio "Attribute to Extract"
// dropdown enforces, since it has no "current item" otherwise.
//
// Catalog Data's own eligibility is wider because its
// "Filter" needs a place to show "the real data of filtered elements" in
// the Executor: eligible when attached to the Prompt,
// *or* when it has an edge to a JSON Extraction node at all
// (findConnectedJsonExtraction) — Filter's whole reason to exist is that
// connection, so a Catalog Data node wired only to a JSON Extraction (not
// the Prompt) still needs to be clickable for its Filter results to be
// reachable.
//
// `execute_query` is also a node type with real execution: always eligible, same reasoning as Get
// Answer/ForEach — its own Query Content config already scopes itself, so it
// doesn't need to be a Prompt neighbor for its Result to make sense.
//
// custom_input's "incremental" sub-type: same "always eligible" reasoning as get_answer/execute_query/for_each —
// its own Increment Value config already scopes itself to a specific
// ForEach, so (unlike every *other* custom_input sub-type) it never needs
// to be a Prompt neighbor for its accumulated Content to make sense.
function isEligibleForContent(
  node: Node<NodeData>,
  promptNodeId: string | undefined,
  edges: Edge<EdgeData>[],
  nodes: Node<NodeData>[]
): boolean {
  if (node.data.nodeType === "prompt") return true;
  if (node.data.nodeType === "get_answer") return true;
  if (node.data.nodeType === "execute_query") return true;
  if (node.data.nodeType === "for_each") return true;
  if (node.data.nodeType === "json_extraction") {
    return findEnclosingForEach(node, nodes) !== null;
  }
  if (node.data.nodeType === "catalog_data") {
    return isAttachedToPrompt(node.id, promptNodeId, edges) || findConnectedJsonExtraction(node, nodes, edges) !== null;
  }
  // Document (its own standalone node type, not a Variable sub-type).
  if (node.data.nodeType === "document") {
    return isAttachedToPrompt(node.id, promptNodeId, edges);
  }
  if (node.data.nodeType === "custom_input") {
    const subtype = node.data.config.input_type;
    if (subtype === "incremental") return true;
    return subtype === "prompt_input" && isAttachedToPrompt(node.id, promptNodeId, edges);
  }
  return false;
}

function FileIcon() {
  return (
    <svg width="12" height="12" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <path
        d="M4 1.5h5L12.5 5v9a1 1 0 0 1-1 1h-7a1 1 0 0 1-1-1v-11a1 1 0 0 1 1-1Z"
        stroke="currentColor"
        strokeWidth="1.1"
        strokeLinejoin="round"
      />
      <path d="M9 1.5V5h3.5" stroke="currentColor" strokeWidth="1.1" strokeLinejoin="round" />
    </svg>
  );
}

// Agents Workspace's execution view: a read-only view of the Agent's workflow graph, reached by
// right-clicking a user prompt message in the chat ("See Workflow"). Clicking
// the Prompt trigger shows that specific message's data (its text, the
// session's Data Source, its attachments); clicking a Variable or Catalog
// Data node directly wired to the Prompt shows a "Content" field sourced from
// that same message — a Prompt Input Variable's Content is the message's
// text, a Document Variable's Content is its file attachments, a Catalog Data
// node's Content is the session's Data Source name. Everything else is
// inert. No execution engine exists yet (AGENT_BUILDER.md) — this only
// surfaces what data WOULD reach each node, it doesn't run anything.
export function WorkflowExecutionView({
  sessionId,
  messageId,
  projectId,
  orgSlug,
}: {
  sessionId: number;
  messageId: number;
  projectId: number;
  orgSlug: string;
}) {
  const { data: session, isLoading: sessionLoading, error: sessionError } = useChatSession(sessionId);
  const {
    data: graph,
    isLoading: graphLoading,
    error: graphError,
  } = useWorkflowGraph(session?.workflow ?? 0, { enabled: !!session });
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  // Which loop iteration's data a ForEach's own panel — and any JSON
  // Extraction node nested inside it — currently reflects, keyed by the
  // ForEach's node id (several loops can be selected independently).
  // Defaults to the first item (index 0) wherever unset, both here and at
  // every read site below.
  const [selectedIterationByForEach, setSelectedIterationByForEach] = useState<Record<string, number>>({});

  // graphToFlow and the If-condition/ForEach evaluation below are computed
  // ahead of the loading/error early returns further down, since
  // useGetAnswerResults (via useQueries) must be called unconditionally on
  // every render — an empty graph (not loaded yet) just means an empty
  // node/edge list and no queries, which is harmless.
  const { nodes, edges } = graph ? graphToFlow(graph) : { nodes: [], edges: [] };
  // Every top-level (not nested in a ForEach) Get Answer node's real answer —
  // needed for an If's Success Condition (its Get Answer child, always
  // top-level per findEnclosingForEach even when nested inside the If
  // itself), a ForEach's Loop Items (its resolved source node), and now also
  // general data-flow edge coloring below — all
  // three share this one fetched set/cache rather than each fetching its own
  // subset.
  const neededGetAnswerNodeIds = [
    ...new Set([
      ...nodes.filter((n) => n.data.nodeType === "get_answer" && findEnclosingForEach(n, nodes) === null).map((n) => n.id),
      ...nodes
        .filter((n) => n.data.nodeType === "for_each")
        .map((n) => findLoopItemsSourceNode(n, nodes, edges))
        .filter((c): c is Node<NodeData> => !!c)
        .map((c) => c.id),
    ]),
  ];
  const getAnswerResultQueries = useGetAnswerResults(sessionId, messageId, neededGetAnswerNodeIds.map(Number));
  const answersByGetAnswerId = new Map<string, Record<string, unknown> | null | undefined>(
    neededGetAnswerNodeIds.map((nodeId, i) => [nodeId, getAnswerResultQueries[i]?.data?.answer])
  );
  // Execute Query's own equivalent — only needed
  // for data-flow edge coloring, since no other feature here derives
  // anything from a *whole set* of Execute Query nodes the way If/ForEach do
  // for Get Answer.
  const topLevelExecuteQueryNodeIds = nodes
    .filter((n) => n.data.nodeType === "execute_query" && findEnclosingForEach(n, nodes) === null)
    .map((n) => Number(n.id));
  const executeQueryReachQueries = useExecuteQueryResults(sessionId, messageId, topLevelExecuteQueryNodeIds);
  const executeQueryReachedIds = new Set<string>(
    topLevelExecuteQueryNodeIds
      .map((nodeId, i) => (executeQueryReachQueries[i]?.data && !executeQueryReachQueries[i]?.data?.error ? String(nodeId) : null))
      .filter((id): id is string => id !== null)
  );
  const promptNodeId = nodes.find((n) => n.data.nodeType === "prompt")?.id;
  const reachedNodeIds = computeReachedNodeIds(nodes, edges, promptNodeId, answersByGetAnswerId, executeQueryReachedIds);
  const highlightedEdgeIds = new Set([
    ...metConditionEdgeIds(nodes, edges, answersByGetAnswerId),
    ...dataFlowEdgeIds(edges, reachedNodeIds),
  ]);
  const decoratedEdges = edges.map((e) =>
    highlightedEdgeIds.has(e.id)
      ? { ...e, style: { ...e.style, stroke: "#16a34a", strokeWidth: 2 }, labelStyle: { fill: "#16a34a", fontWeight: 700 } }
      : e
  );

  // Computed ahead of the loading/error early returns further down for the
  // same reason as neededGetAnswerNodeIds above — useCatalogDataExport must
  // be called unconditionally on every render. (promptNodeId itself is
  // computed earlier now, alongside reachedNodeIds.)
  const selectedNode = nodes.find((n) => n.id === selectedNodeId) ?? null;
  const selectedCatalogDataGroups = Array.isArray(selectedNode?.data.config.catalog_data_groups)
    ? (selectedNode.data.config.catalog_data_groups as CatalogDataGroup[])
    : [];
  const selectedCatalogFilter =
    selectedNode?.data.nodeType === "catalog_data"
      ? (selectedNode.data.config.filter as Partial<CatalogDataFilter> | undefined)
      : undefined;
  const catalogFilterComparisonArray =
    selectedNode && selectedCatalogFilter?.enabled
      ? resolveCatalogFilterComparisonArray(selectedNode, nodes, edges, answersByGetAnswerId, selectedIterationByForEach)
      : null;
  const catalogExportQuery = useCatalogDataExport(session?.datasource ?? 0, selectedCatalogDataGroups, {
    enabled: !!session && !!selectedCatalogFilter?.enabled,
  });

  // "See all data" — not always the node's *whole* unfiltered export. When
  // Filter is enabled and resolved (same catalogFilterComparisonArray the
  // "Filtered results" section below already computes and shows inline),
  // this appends filterField/filterOperator/filterIds query params so
  // /catalog-data itself narrows the one filtered group down server-side
  // before rendering, rather than dumping every record. Empty (falls back to
  // the plain unfiltered link) whenever the filter isn't enabled, isn't
  // resolved yet, or targets "ds" (filters by name, not id — never
  // filterable here, same as the inline section below).
  const seeAllDataFilterGroup =
    selectedCatalogFilter?.enabled && selectedCatalogFilter.field ? catalogFilterFieldGroup(selectedCatalogFilter.field) : null;
  const seeAllDataFilterQuery =
    seeAllDataFilterGroup && seeAllDataFilterGroup !== "ds" && catalogFilterComparisonArray && selectedCatalogFilter?.field && selectedCatalogFilter.operator
      ? `&filterField=${encodeURIComponent(selectedCatalogFilter.field)}&filterOperator=${selectedCatalogFilter.operator}&filterIds=${encodeURIComponent(catalogFilterComparisonArray.map(String).join(","))}`
      : "";

  // Execute Query's inline "SQL Query" field —
  // which (nodeId, loopIndex) to live-fetch for the currently selected node,
  // computed ahead of the early returns below for the same
  // unconditional-hooks reason as everything else here. Mirrors the
  // iteration resolution the panel's own JSX already does further down
  // (findEnclosingForEach + resolveLoopItemsArray + selectedIterationByForEach)
  // — needed a beat earlier since useExecuteQueryResult itself needs the
  // resolved loop_index up front, not just at render time.
  const selectedExecuteQueryEnclosingForEach =
    selectedNode?.data.nodeType === "execute_query" ? findEnclosingForEach(selectedNode, nodes) : null;
  const selectedExecuteQueryLoopItems = selectedExecuteQueryEnclosingForEach
    ? resolveLoopItemsArray(selectedExecuteQueryEnclosingForEach, nodes, edges, answersByGetAnswerId)
    : null;
  const selectedExecuteQueryLoopIndex =
    selectedExecuteQueryEnclosingForEach && selectedExecuteQueryLoopItems && selectedExecuteQueryLoopItems.length > 0
      ? Math.min(selectedIterationByForEach[selectedExecuteQueryEnclosingForEach.id] ?? 0, selectedExecuteQueryLoopItems.length - 1)
      : undefined;
  // Only actually fetch once nesting is either resolved to a real iteration,
  // or this node isn't nested at all — a nested node whose ForEach hasn't
  // resolved any items yet has no well-defined loop_index to fetch.
  const executeQueryResultNodeId =
    selectedNode?.data.nodeType === "execute_query" && (!selectedExecuteQueryEnclosingForEach || selectedExecuteQueryLoopIndex !== undefined)
      ? Number(selectedNode.id)
      : undefined;
  const executeQueryResult = useExecuteQueryResult(sessionId, messageId, executeQueryResultNodeId, selectedExecuteQueryLoopIndex);

  // Incremental Variable's accumulated "iteration elements" preview
  // (for the step-list Increment Value Editor — see workflow-canvas.tsx's own
  // Increment Value derived state for the Studio-side mirror of the same
  // "direct relation" node resolution) — computed ahead of the early
  // returns below for the same unconditional-hooks reason as everything
  // else here. Only populated when the currently selected node is a
  // custom_input node whose own sub-type is "incremental" and it's nested
  // inside a ForEach with a real, resolved item list — mirrors
  // get_answer_runner.py's own _resolve_incremental_value/
  // _resolve_increment_value_step exactly (same "linked node must be
  // nested in this exact same ForEach" restriction, same per-iteration,
  // per-step assembly).
  const selectedIsIncremental =
    selectedNode?.data.nodeType === "custom_input" && selectedNode.data.config.input_type === "incremental";
  const incrementalEnclosingForEach = selectedIsIncremental && selectedNode ? findEnclosingForEach(selectedNode, nodes) : null;
  const incrementalItems = incrementalEnclosingForEach
    ? resolveLoopItemsArray(incrementalEnclosingForEach, nodes, edges, answersByGetAnswerId)
    : null;
  const incrementValueSteps =
    selectedIsIncremental && selectedNode
      ? ((selectedNode.data.config.increment_value_steps as IncrementValueStep[] | undefined) ?? [])
      : [];

  // Each related_item step's real referenced node, resolved by
  // (nodeType, label) and restricted to the same "direct relation" the
  // Studio picker itself enforces (nested in this exact same ForEach, or —
  // for a "for_each" step — the ForEach itself), deduplicated below by id
  // since several steps can reference the same node.
  const incrementValueStepNodes = new Map<string, Node<NodeData> | undefined>(
    incrementValueSteps.filter(isRelatedItemStep).map((step) => [
      step.id,
      incrementalEnclosingForEach
        ? nodes.find(
            (n) =>
              n.data.nodeType === step.nodeType &&
              n.data.label === step.nodeLabel &&
              (step.nodeType === "for_each"
                ? n.id === incrementalEnclosingForEach.id
                : findEnclosingForEach(n, nodes)?.id === incrementalEnclosingForEach.id)
          )
        : undefined,
    ])
  );
  const incrementValueLoopIndices = incrementalItems ? incrementalItems.map((_, i) => i) : [];
  const incrementValueGetAnswerNodeIds = [
    ...new Set(
      incrementValueSteps
        .filter(isRelatedItemStep)
        .filter((step) => step.nodeType === "get_answer")
        .map((step) => incrementValueStepNodes.get(step.id))
        .filter((n): n is Node<NodeData> => !!n)
        .map((n) => Number(n.id))
    ),
  ];
  const incrementValueExecuteQueryNodeIds = [
    ...new Set(
      incrementValueSteps
        .filter(isRelatedItemStep)
        .filter((step) => step.nodeType === "execute_query")
        .map((step) => incrementValueStepNodes.get(step.id))
        .filter((n): n is Node<NodeData> => !!n)
        .map((n) => Number(n.id))
    ),
  ];
  const incrementValueCatalogDataNodes = [
    ...new Map(
      incrementValueSteps
        .filter(isRelatedItemStep)
        .filter((step) => step.nodeType === "catalog_data")
        .map((step) => incrementValueStepNodes.get(step.id))
        .filter((n): n is Node<NodeData> => !!n)
        .map((n) => [n.id, n] as const)
    ).values(),
  ];
  const incrementValueGetAnswerRequests = incrementValueGetAnswerNodeIds.flatMap((nodeId) =>
    incrementValueLoopIndices.map((loopIndex) => ({ nodeId, loopIndex }))
  );
  const incrementValueExecuteQueryRequests = incrementValueExecuteQueryNodeIds.flatMap((nodeId) =>
    incrementValueLoopIndices.map((loopIndex) => ({ nodeId, loopIndex }))
  );
  const incrementalGetAnswerResults = useGetAnswerResultsAtIterations(sessionId, messageId, incrementValueGetAnswerRequests);
  const incrementalExecuteQueryResults = useExecuteQueryResultsAtIterations(sessionId, messageId, incrementValueExecuteQueryRequests);
  const incrementalGetAnswerValueByKey = new Map<string, unknown>(
    incrementValueGetAnswerRequests.map((req, i) => [`${req.nodeId}:${req.loopIndex}`, incrementalGetAnswerResults[i]?.data?.answer])
  );
  const incrementalExecuteQueryValueByKey = new Map<string, unknown>(
    incrementValueExecuteQueryRequests.map((req, i) => [`${req.nodeId}:${req.loopIndex}`, incrementalExecuteQueryResults[i]?.data?.result])
  );
  const incrementValueCatalogDataGroupSets = incrementValueCatalogDataNodes.map((n) =>
    Array.isArray(n.data.config.catalog_data_groups) ? (n.data.config.catalog_data_groups as CatalogDataGroup[]) : []
  );
  const incrementalCatalogExportQueries = useCatalogDataExportsForGroups(
    session?.datasource ?? 0,
    incrementValueCatalogDataGroupSets,
    { enabled: !!session && incrementValueCatalogDataNodes.length > 0 }
  );
  const incrementalCatalogExportByNodeId = new Map<string, { data: Record<string, unknown> | undefined; groups: CatalogDataGroup[] }>(
    incrementValueCatalogDataNodes.map((n, i) => [
      n.id,
      { data: incrementalCatalogExportQueries[i]?.data as Record<string, unknown> | undefined, groups: incrementValueCatalogDataGroupSets[i] },
    ])
  );
  const incrementValueStillSettling =
    incrementalGetAnswerResults.some((q) => q.isLoading) ||
    incrementalExecuteQueryResults.some((q) => q.isLoading) ||
    incrementalCatalogExportQueries.some((q) => q.isLoading);

  const base = `/orgs/${orgSlug}/projects/${projectId}/agents-workspace`;
  const chatHref = `${base}/${sessionId}`;

  if (sessionLoading) return <p className="p-4 text-sm text-muted-foreground">Loading…</p>;
  if (sessionError || !session) return <p className="p-4 text-sm text-error">Failed to load this chat.</p>;

  const message = session.messages.find((m) => m.id === messageId);
  if (!message) return <p className="p-4 text-sm text-error">This message no longer exists.</p>;

  if (graphLoading) return <p className="p-4 text-sm text-muted-foreground">Loading…</p>;
  if (graphError || !graph) return <p className="p-4 text-sm text-error">Failed to load the workflow.</p>;

  return (
    <div className="flex h-full flex-col gap-3">
      <div className="flex items-center justify-between rounded-xl border border-border bg-gradient-to-r from-primary/10 via-secondary/5 to-transparent p-4 shadow-sm">
        <div className="min-w-0">
          <Link href={chatHref} className="text-xs text-muted-foreground hover:underline">
            ← Back to chat
          </Link>
          <div className="mt-1 flex flex-wrap items-center gap-2">
            <h1 className="truncate text-lg font-semibold text-foreground">{graph.name}</h1>
            <span className="rounded-full border border-border bg-muted/40 px-2.5 py-0.5 text-xs text-muted-foreground">
              Read-only — no execution engine yet
            </span>
          </div>
        </div>
      </div>

      <div className="flex flex-1 gap-3">
        <div
          data-testid="agent-execution-canvas"
          className="h-[72vh] flex-1 rounded-lg border border-border"
        >
          <ReactFlow
            nodes={nodes}
            edges={decoratedEdges}
            nodeTypes={nodeTypes}
            nodesDraggable={false}
            nodesConnectable={false}
            elementsSelectable
            onNodeClick={(_, node) => {
              setSelectedNodeId(isEligibleForContent(node, promptNodeId, edges, nodes) ? node.id : null);
            }}
            onPaneClick={() => setSelectedNodeId(null)}
            fitView
            minZoom={0.2}
            proOptions={{ hideAttribution: true }}
          >
            <Background />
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
          </ReactFlow>
        </div>

        <aside
          data-testid="execution-inspector"
          className="w-80 shrink-0 space-y-4 overflow-y-auto rounded-lg border border-border p-4"
        >
          {!selectedNode ? (
            <p className="text-sm text-muted-foreground">
              Click the Prompt trigger, a Get Answer node, or an attached Variable/Catalog Data node to see its data.
            </p>
          ) : selectedNode.data.nodeType === "prompt" ? (
            <div className="space-y-4" data-testid="prompt-execution-data">
              <div>
                <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Prompt trigger</p>
                <p className="text-sm font-medium text-foreground">{selectedNode.data.label || "Prompt"}</p>
              </div>
              <div className="space-y-1">
                <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">User prompt</p>
                <p className="whitespace-pre-wrap rounded-lg border border-border bg-muted/20 p-2.5 text-sm text-foreground">
                  {message.content || <span className="text-muted-foreground">(no text — attachment only)</span>}
                </p>
              </div>
              <div className="space-y-1">
                <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Data source</p>
                <p className="text-sm text-foreground">{session.datasource_name}</p>
              </div>
              <div className="space-y-1">
                <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Files</p>
                {message.attachments.length === 0 ? (
                  <p className="text-sm text-muted-foreground">No files attached.</p>
                ) : (
                  <div className="flex flex-wrap gap-1.5">
                    {message.attachments.map((attachment) => (
                      <a
                        key={attachment.id}
                        href={attachment.file}
                        target="_blank"
                        rel="noreferrer"
                        className="flex items-center gap-1 rounded-full border border-border bg-background px-2.5 py-1 text-xs text-foreground hover:underline"
                      >
                        <FileIcon />
                        {attachment.original_filename}
                      </a>
                    ))}
                  </div>
                )}
              </div>
            </div>
          ) : selectedNode.data.nodeType === "catalog_data" ? (
            <div className="space-y-4" data-testid="catalog-data-execution-data">
              <div>
                <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                  {NODE_TYPE_LABELS.catalog_data}
                </p>
                <p className="text-sm font-medium text-foreground">
                  {selectedNode.data.label || NODE_TYPE_LABELS.catalog_data}
                </p>
              </div>
              <div className="space-y-1">
                <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Content</p>
                <p className="text-sm text-foreground" data-testid="execution-content">
                  {session.datasource_name}
                </p>
              </div>
              <a
                href={`/catalog-data?datasource=${session.datasource}&groups=${encodeURIComponent(selectedCatalogDataGroups.join(","))}${seeAllDataFilterQuery}`}
                target="_blank"
                rel="noreferrer"
                data-testid="see-all-data-link"
                className="inline-block text-xs font-medium text-primary hover:underline"
              >
                See all data →
              </a>
              {selectedCatalogFilter?.enabled && (
                <div className="space-y-1 border-t border-border pt-3">
                  <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Filtered results</p>
                  {(() => {
                    if (!catalogFilterComparisonArray) {
                      return (
                        <p className="text-xs text-muted-foreground" data-testid="catalog-filter-results">
                          Not resolved yet — its linked JSON Extraction node needs a real, array-valued attribute for
                          the selected loop iteration.
                        </p>
                      );
                    }
                    const filterGroup = selectedCatalogFilter.field ? catalogFilterFieldGroup(selectedCatalogFilter.field) : null;
                    if (!filterGroup) {
                      return (
                        <p className="text-xs text-muted-foreground" data-testid="catalog-filter-results">
                          No Catalog data element selected on the Filter yet.
                        </p>
                      );
                    }
                    // "DS Catalog" filters by name, not id (DS Name/Database
                    // Name — CATALOG_FILTER_FIELDS_BY_GROUP.ds) — a Catalog
                    // Data node is always scoped to one specific Data Source
                    // already, so there's no list of DS records to narrow
                    // down here the way there is for tables/columns/relations.
                    if (filterGroup === "ds") {
                      return (
                        <p className="text-xs text-muted-foreground" data-testid="catalog-filter-results">
                          DS Catalog filters by name, not id — not shown here.
                        </p>
                      );
                    }
                    if (catalogExportQuery.isLoading) {
                      return (
                        <p className="text-xs text-muted-foreground" data-testid="catalog-filter-results">
                          Loading…
                        </p>
                      );
                    }
                    if (catalogExportQuery.isError || !catalogExportQuery.data) {
                      return (
                        <p className="text-xs text-error" data-testid="catalog-filter-results">
                          Failed to load catalog data.
                        </p>
                      );
                    }
                    const records = (catalogExportQuery.data[filterGroup] ?? []) as { id: number }[];
                    const matches = filterCatalogRecordsById(
                      records,
                      catalogFilterComparisonArray,
                      selectedCatalogFilter.operator ?? "in",
                      selectedCatalogFilter.field ?? ""
                    );
                    return (
                      <div data-testid="catalog-filter-results" className="space-y-1">
                        <p className="text-xs text-muted-foreground">
                          {matches.length} matching {CATALOG_DATA_GROUP_LABELS[filterGroup]} item
                          {matches.length === 1 ? "" : "s"}
                        </p>
                        {matches.length > 0 && (
                          <ul className="modern-scrollbar max-h-56 space-y-1 overflow-y-auto">
                            {matches.map((record) => (
                              <li
                                key={record.id}
                                className="rounded-lg border border-border bg-muted/20 px-2.5 py-1.5 text-xs text-foreground"
                              >
                                {summarizeCatalogRecord(filterGroup, record as unknown as Record<string, unknown>)}
                              </li>
                            ))}
                          </ul>
                        )}
                      </div>
                    );
                  })()}
                </div>
              )}
            </div>
          ) : selectedNode.data.nodeType === "get_answer" ? (
            <div className="space-y-4" data-testid="get-answer-execution-data">
              <div>
                <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                  {NODE_TYPE_LABELS.get_answer}
                </p>
                <p className="text-sm font-medium text-foreground">
                  {selectedNode.data.label || NODE_TYPE_LABELS.get_answer}
                </p>
              </div>
              <p className="text-xs text-muted-foreground">
                Runs automatically against the LLM when a message is sent — this opens the exact prompt that was
                built and the answer it returned.
              </p>
              {(() => {
                // A Get Answer node nested inside a ForEach now runs once
                // per real loop item instead of once per message
                // (real per-iteration execution), so there's no single "the" result to link to
                // anymore — same iteration picker (and same
                // selectedIterationByForEach state, keyed by the enclosing
                // ForEach's own id) the ForEach/JSON Extraction panels
                // already use, so picking an iteration here stays in sync
                // with picking one on either of those.
                const enclosingForEach = findEnclosingForEach(selectedNode, nodes);
                if (!enclosingForEach) {
                  return (
                    <a
                      href={`/get-answer-result?session=${sessionId}&message=${messageId}&node=${selectedNode.id}`}
                      target="_blank"
                      rel="noreferrer"
                      data-testid="see-full-prompt-and-answer-link"
                      className="inline-block text-xs font-medium text-primary hover:underline"
                    >
                      See full prompt and answer →
                    </a>
                  );
                }
                const items = resolveLoopItemsArray(enclosingForEach, nodes, edges, answersByGetAnswerId);
                if (!items || items.length === 0) {
                  return (
                    <p className="text-xs text-muted-foreground">
                      No resolved iterations yet — its ForEach loop needs a resolved Loop Items list first (select
                      that node to check).
                    </p>
                  );
                }
                const selectedIndex = Math.min(selectedIterationByForEach[enclosingForEach.id] ?? 0, items.length - 1);
                return (
                  <>
                    <div className="space-y-1">
                      <label className="text-xs font-medium text-muted-foreground">Iteration</label>
                      <select
                        data-testid="get-answer-iteration-select"
                        value={selectedIndex}
                        onChange={(e) =>
                          setSelectedIterationByForEach((prev) => ({ ...prev, [enclosingForEach.id]: Number(e.target.value) }))
                        }
                        className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
                      >
                        {items.map((_, i) => (
                          <option key={i} value={i}>
                            Item {i + 1} of {items.length}
                          </option>
                        ))}
                      </select>
                    </div>
                    <a
                      href={`/get-answer-result?session=${sessionId}&message=${messageId}&node=${selectedNode.id}&loop_index=${selectedIndex}`}
                      target="_blank"
                      rel="noreferrer"
                      data-testid="see-full-prompt-and-answer-link"
                      className="inline-block text-xs font-medium text-primary hover:underline"
                    >
                      See full prompt and answer →
                    </a>
                  </>
                );
              })()}
            </div>
          ) : selectedNode.data.nodeType === "execute_query" ? (
            <div className="space-y-4" data-testid="execute-query-execution-data">
              <div>
                <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                  {NODE_TYPE_LABELS.execute_query}
                </p>
                <p className="text-sm font-medium text-foreground">
                  {selectedNode.data.label || NODE_TYPE_LABELS.execute_query}
                </p>
              </div>
              <p className="text-xs text-muted-foreground">
                Runs automatically against the Trigger Prompt&apos;s datasource when a message is sent.
              </p>
              {(() => {
                // Same real per-iteration shape Get Answer's own panel above
                // uses — an Execute Query node
                // nested inside a ForEach runs once per real loop item, so
                // there's no single "the" result; the same
                // selectedIterationByForEach state keeps this in sync with
                // whichever iteration is picked on the ForEach/Get
                // Answer/JSON Extraction panels. Reuses the *same*
                // derivation computed above (ahead of the early returns) for
                // useExecuteQueryResult, rather than re-resolving it here.
                const enclosingForEach = selectedExecuteQueryEnclosingForEach;
                const resultHref = (loopIndex?: number) =>
                  `/execute-query-result?session=${sessionId}&message=${messageId}&node=${selectedNode.id}${
                    loopIndex !== undefined ? `&loop_index=${loopIndex}` : ""
                  }`;

                // The nested-but-unresolved case — no well-defined iteration
                // to fetch a SQL Query field or a Result link for at all.
                if (enclosingForEach && (!selectedExecuteQueryLoopItems || selectedExecuteQueryLoopItems.length === 0)) {
                  return (
                    <p className="text-xs text-muted-foreground">
                      No resolved iterations yet — its ForEach loop needs a resolved Loop Items list first (select
                      that node to check).
                    </p>
                  );
                }

                // SQL Query — the actual
                // resolved query text that was (or is being) run for this
                // iteration, fetched live via useExecuteQueryResult rather
                // than requiring a click-through to "See all data" just to
                // see what ran. Execution is dispatched to Celery
                // (Thirteenth step) — a run genuinely still in flight and a
                // node that will never run both 404 identically at first,
                // so this distinguishes "still checking" (still polling)
                // from "hasn't run" (polling exhausted) rather than showing
                // a raw, permanent-looking error the instant the panel opens.
                const sqlQueryField = (() => {
                  if (executeQueryResult.isLoading) {
                    return <p className="text-xs text-muted-foreground">Loading…</p>;
                  }
                  if (executeQueryResult.isError) {
                    return (
                      <p className="text-xs text-muted-foreground">
                        {executeQueryResult.isFetching
                          ? "Not run yet — checking again shortly…"
                          : "This iteration hasn't run yet."}
                      </p>
                    );
                  }
                  return (
                    <>
                      <pre
                        data-testid="execute-query-sql-query"
                        className="modern-scrollbar max-h-40 overflow-auto whitespace-pre-wrap rounded-lg border border-border bg-muted/20 p-2.5 font-mono text-xs text-foreground"
                      >
                        {executeQueryResult.data?.query}
                      </pre>
                      {executeQueryResult.data?.error && (
                        <p className="text-xs text-error">{executeQueryResult.data.error}</p>
                      )}
                    </>
                  );
                })();

                return (
                  <>
                    {enclosingForEach && selectedExecuteQueryLoopItems && (
                      <div className="space-y-1">
                        <label className="text-xs font-medium text-muted-foreground">Iteration</label>
                        <select
                          data-testid="execute-query-iteration-select"
                          value={selectedExecuteQueryLoopIndex}
                          onChange={(e) =>
                            setSelectedIterationByForEach((prev) => ({ ...prev, [enclosingForEach.id]: Number(e.target.value) }))
                          }
                          className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
                        >
                          {selectedExecuteQueryLoopItems.map((_, i) => (
                            <option key={i} value={i}>
                              Item {i + 1} of {selectedExecuteQueryLoopItems.length}
                            </option>
                          ))}
                        </select>
                      </div>
                    )}
                    <div className="space-y-1">
                      <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">SQL Query</p>
                      {sqlQueryField}
                    </div>
                    <div className="space-y-1 border-t border-border pt-3">
                      <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Result</p>
                      <a
                        href={resultHref(selectedExecuteQueryLoopIndex)}
                        target="_blank"
                        rel="noreferrer"
                        data-testid="execute-query-see-all-data-link"
                        className="inline-block text-xs font-medium text-primary hover:underline"
                      >
                        See all data →
                      </a>
                    </div>
                  </>
                );
              })()}
            </div>
          ) : selectedNode.data.nodeType === "for_each" ? (
            <div className="space-y-4" data-testid="for-each-execution-data">
              <div>
                <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                  {NODE_TYPE_LABELS.for_each}
                </p>
                <p className="text-sm font-medium text-foreground">
                  {selectedNode.data.label || NODE_TYPE_LABELS.for_each}
                </p>
              </div>
              {(() => {
                const items = resolveLoopItemsArray(selectedNode, nodes, edges, answersByGetAnswerId);
                if (!items) {
                  return (
                    <p className="text-xs text-muted-foreground">
                      No resolved items yet — connect this loop to a Get Answer node (directly, or via an If node
                      wrapping one), select its Loop Items field, and send a message.
                    </p>
                  );
                }
                if (items.length === 0) {
                  return <p className="text-xs text-muted-foreground">This loop&apos;s real list is empty for this message.</p>;
                }
                const selectedIndex = Math.min(selectedIterationByForEach[selectedNode.id] ?? 0, items.length - 1);
                return (
                  <>
                    <div className="space-y-1">
                      <label className="text-xs font-medium text-muted-foreground">Iteration</label>
                      <select
                        data-testid="for-each-iteration-select"
                        value={selectedIndex}
                        onChange={(e) =>
                          setSelectedIterationByForEach((prev) => ({ ...prev, [selectedNode.id]: Number(e.target.value) }))
                        }
                        className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
                      >
                        {items.map((_, i) => (
                          <option key={i} value={i}>
                            Item {i + 1} of {items.length}
                          </option>
                        ))}
                      </select>
                      <p className="text-xs text-muted-foreground">
                        Any JSON Extraction node nested inside this loop reflects this same iteration.
                      </p>
                    </div>
                    <div className="space-y-1">
                      <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Item data</p>
                      <pre
                        data-testid="execution-content"
                        className="modern-scrollbar max-h-72 overflow-auto whitespace-pre-wrap rounded-lg border border-border bg-muted/20 p-2.5 font-mono text-xs text-foreground"
                      >
                        {JSON.stringify(items[selectedIndex], null, 2)}
                      </pre>
                    </div>
                  </>
                );
              })()}
            </div>
          ) : selectedNode.data.nodeType === "json_extraction" ? (
            <div className="space-y-4" data-testid="json-extraction-execution-data">
              <div>
                <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                  {NODE_TYPE_LABELS.json_extraction}
                </p>
                <p className="text-sm font-medium text-foreground">
                  {selectedNode.data.label || NODE_TYPE_LABELS.json_extraction}
                </p>
              </div>
              {(() => {
                const parentForEach = findEnclosingForEach(selectedNode, nodes) ?? undefined;
                const items = parentForEach ? resolveLoopItemsArray(parentForEach, nodes, edges, answersByGetAnswerId) : null;
                if (!parentForEach || !items || items.length === 0) {
                  return (
                    <p className="text-xs text-muted-foreground">
                      No resolved data yet — its ForEach loop needs a resolved Loop Items list first (select that
                      node to check).
                    </p>
                  );
                }
                const selectedIndex = Math.min(selectedIterationByForEach[parentForEach.id] ?? 0, items.length - 1);
                const value = resolveExtractedValue(selectedNode, parentForEach, nodes, edges, answersByGetAnswerId, selectedIndex);
                return (
                  <div className="space-y-1">
                    <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                      Content{" "}
                      <span className="normal-case text-muted-foreground">
                        (item {selectedIndex + 1} of {items.length} — pick a different iteration on the ForEach node)
                      </span>
                    </p>
                    {value === undefined ? (
                      <p className="text-sm text-muted-foreground" data-testid="execution-content">
                        No attribute selected, or not present on this item.
                      </p>
                    ) : (
                      <pre
                        data-testid="execution-content"
                        className="modern-scrollbar max-h-72 overflow-auto whitespace-pre-wrap rounded-lg border border-border bg-muted/20 p-2.5 font-mono text-xs text-foreground"
                      >
                        {typeof value === "string" ? value : JSON.stringify(value, null, 2)}
                      </pre>
                    )}
                  </div>
                );
              })()}
            </div>
          ) : selectedNode.data.nodeType === "document" ? (
            // Document's own standalone panel (not a Variable sub-type, so it gets its own
            // header/testid here instead of sharing "Variable"'s). Content
            // is still the triggering message's file attachments — there's
            // no separate document-text field in the data model today, so
            // the attachments *are* the only "document" data that exists.
            <div className="space-y-4" data-testid="document-execution-data">
              <div>
                <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                  {NODE_TYPE_LABELS.document}
                </p>
                <p className="text-sm font-medium text-foreground">
                  {selectedNode.data.label || NODE_TYPE_LABELS.document}
                </p>
              </div>
              <div className="space-y-1">
                <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Content</p>
                {message.attachments.length === 0 ? (
                  <p className="text-sm text-muted-foreground" data-testid="execution-content">
                    No files attached.
                  </p>
                ) : (
                  <div className="flex flex-wrap gap-1.5" data-testid="execution-content">
                    {message.attachments.map((attachment) => (
                      <a
                        key={attachment.id}
                        href={attachment.file}
                        target="_blank"
                        rel="noreferrer"
                        className="flex items-center gap-1 rounded-full border border-border bg-background px-2.5 py-1 text-xs text-foreground hover:underline"
                      >
                        <FileIcon />
                        {attachment.original_filename}
                      </a>
                    ))}
                  </div>
                )}
              </div>
            </div>
          ) : (
            <div className="space-y-4" data-testid="variable-execution-data">
              <div>
                <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                  {NODE_TYPE_LABELS.custom_input}
                </p>
                <p className="text-sm font-medium text-foreground">
                  {selectedNode.data.label || NODE_TYPE_LABELS.custom_input}
                </p>
              </div>
              <div className="space-y-1">
                <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Content</p>
                {selectedNode.data.config.input_type === "incremental" ? (
                  (() => {
                    // Incremental Variable — every
                    // real iteration's own whole value from its linked node,
                    // joined into one numbered text, mirroring
                    // get_answer_runner.py's own _resolve_incremental_value
                    // exactly (including numbering only the elements that
                    // actually resolved, same as that function's own
                    // enumerate(elements) — not the original iteration index).
                    if (!incrementalEnclosingForEach) {
                      return (
                        <p className="text-sm text-muted-foreground" data-testid="execution-content">
                          This Variable isn&apos;t nested inside a ForEach loop.
                        </p>
                      );
                    }
                    if (!incrementalItems || incrementalItems.length === 0) {
                      return (
                        <p className="text-sm text-muted-foreground" data-testid="execution-content">
                          No resolved iterations yet — its ForEach loop needs a resolved Loop Items list first.
                        </p>
                      );
                    }
                    if (incrementValueSteps.length === 0) {
                      return (
                        <p className="text-sm text-muted-foreground" data-testid="execution-content">
                          No Increment Value configured yet.
                        </p>
                      );
                    }

                    const elements: string[] = [];
                    for (let i = 0; i < incrementalItems.length; i++) {
                      const parts: string[] = [];
                      for (const step of incrementValueSteps) {
                        const resolved = resolveIncrementValueStepAtIteration(
                          step,
                          incrementalEnclosingForEach,
                          incrementalItems[i],
                          nodes,
                          edges,
                          answersByGetAnswerId,
                          incrementalGetAnswerValueByKey,
                          incrementalExecuteQueryValueByKey,
                          incrementalCatalogExportByNodeId,
                          i
                        );
                        if (resolved) parts.push(resolved);
                      }
                      const element = parts.join("\n");
                      if (element) elements.push(element);
                    }

                    if (elements.length === 0) {
                      return (
                        <p className="text-sm text-muted-foreground" data-testid="execution-content">
                          {incrementValueStillSettling ? "Loading…" : "No resolved iteration data yet."}
                        </p>
                      );
                    }
                    return (
                      <pre
                        data-testid="execution-content"
                        className="modern-scrollbar max-h-72 overflow-auto whitespace-pre-wrap rounded-lg border border-border bg-muted/20 p-2.5 font-mono text-xs text-foreground"
                      >
                        {elements.map((element, i) => `${i + 1}. ${element}`).join("\n")}
                      </pre>
                    );
                  })()
                ) : (
                  <p
                    className="whitespace-pre-wrap rounded-lg border border-border bg-muted/20 p-2.5 text-sm text-foreground"
                    data-testid="execution-content"
                  >
                    {message.content || <span className="text-muted-foreground">(no text — attachment only)</span>}
                  </p>
                )}
              </div>
            </div>
          )}
        </aside>
      </div>
    </div>
  );
}
