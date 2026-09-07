import type { Edge, Node } from "@xyflow/react";
import { describe, expect, it } from "vitest";
import { findEnclosingForEach, type EdgeData, type NodeData } from "../../../../agents-studio/[workflowId]/workflow-canvas";
import {
  catalogFilterFieldGroup,
  evaluateIfCondition,
  evaluateSuccessConditionOperator,
  filterCatalogRecordsById,
  metConditionEdgeIds,
  resolveCatalogDataContentAtIteration,
  resolveCatalogFilterComparisonArray,
  resolveExtractedValue,
  resolveLoopItemsArray,
  summarizeCatalogRecord,
} from "./workflow-execution-view";

function node(
  id: string,
  nodeType: NodeData["nodeType"],
  config: Record<string, unknown> = {},
  parentId?: string
): Node<NodeData> {
  return { id, position: { x: 0, y: 0 }, parentId, data: { nodeType, label: "", config } };
}

function edge(id: string, source: string, target: string, edgeType: EdgeData["edgeType"]): Edge<EdgeData> {
  return { id, source, target, data: { edgeType } };
}

describe("evaluateSuccessConditionOperator", () => {
  it("equals compares as strings, including boolean/number coercion", () => {
    expect(evaluateSuccessConditionOperator("equals", "true", "true")).toBe(true);
    expect(evaluateSuccessConditionOperator("equals", true, "true")).toBe(true);
    expect(evaluateSuccessConditionOperator("equals", "false", "true")).toBe(false);
  });

  it("contains/starts_with/ends_with", () => {
    expect(evaluateSuccessConditionOperator("contains", "hello world", "world")).toBe(true);
    expect(evaluateSuccessConditionOperator("contains", "hello world", "xyz")).toBe(false);
    expect(evaluateSuccessConditionOperator("starts_with", "hello world", "hello")).toBe(true);
    expect(evaluateSuccessConditionOperator("ends_with", "hello world", "world")).toBe(true);
  });

  it("numeric operators coerce both sides to numbers", () => {
    expect(evaluateSuccessConditionOperator("gte", 5, "5")).toBe(true);
    expect(evaluateSuccessConditionOperator("gte", 4, "5")).toBe(false);
    expect(evaluateSuccessConditionOperator("lte", "3", "5")).toBe(true);
    expect(evaluateSuccessConditionOperator("lt", 5, "5")).toBe(false);
    expect(evaluateSuccessConditionOperator("gt", 6, "5")).toBe(true);
  });

  it("numeric operators return false (not throw) on non-numeric input", () => {
    expect(evaluateSuccessConditionOperator("gte", "not-a-number", "5")).toBe(false);
  });
});

describe("evaluateIfCondition", () => {
  const ifNode = node("if1", "if_condition", { success_condition: { operator: "equals", value: "true" } });
  const getAnswerChild = node("ga1", "get_answer", { response_value: { key: "response", value: "" } }, "if1");

  it("returns true/false based on the child's real answer at the configured Response Value key", () => {
    expect(evaluateIfCondition(ifNode, getAnswerChild, { response: "true" })).toBe(true);
    expect(evaluateIfCondition(ifNode, getAnswerChild, { response: "false" })).toBe(false);
  });

  it("returns null when there's no child node", () => {
    expect(evaluateIfCondition(ifNode, undefined, { response: "true" })).toBeNull();
  });

  it("returns null when the child isn't a Get Answer node (e.g. Execute Query never executes)", () => {
    const executeQueryChild = node("eq1", "execute_query", {}, "if1");
    expect(evaluateIfCondition(ifNode, executeQueryChild, { response: "true" })).toBeNull();
  });

  it("returns null when the child hasn't run for this message yet", () => {
    expect(evaluateIfCondition(ifNode, getAnswerChild, null)).toBeNull();
    expect(evaluateIfCondition(ifNode, getAnswerChild, undefined)).toBeNull();
  });

  it("returns null when the Get Answer child has no Response Value key configured", () => {
    const unconfiguredChild = node("ga2", "get_answer", {}, "if1");
    expect(evaluateIfCondition(ifNode, unconfiguredChild, { response: "true" })).toBeNull();
  });

  it("returns null when the If node has no Success Condition configured", () => {
    const unconfiguredIf = node("if2", "if_condition", {});
    expect(evaluateIfCondition(unconfiguredIf, getAnswerChild, { response: "true" })).toBeNull();
  });

  it("returns null when the answer doesn't contain the configured key", () => {
    expect(evaluateIfCondition(ifNode, getAnswerChild, { something_else: "true" })).toBeNull();
  });
});

describe("metConditionEdgeIds", () => {
  const ifNode = node("if1", "if_condition", { success_condition: { operator: "equals", value: "true" } });
  const getAnswerChild = node("ga1", "get_answer", { response_value: { key: "response", value: "" } }, "if1");
  const trueTarget = node("true-target", "prompt");
  const falseTarget = node("false-target", "prompt");
  const nodes = [ifNode, getAnswerChild, trueTarget, falseTarget];
  const edges = [
    edge("e-true", "if1", "true-target", "condition_true"),
    edge("e-false", "if1", "false-target", "condition_false"),
  ];

  it("highlights the condition_true edge when the condition is met", () => {
    const answers = new Map([["ga1", { response: "true" }]]);
    expect(metConditionEdgeIds(nodes, edges, answers)).toEqual(new Set(["e-true"]));
  });

  it("highlights the condition_false edge when the condition is not met", () => {
    const answers = new Map([["ga1", { response: "false" }]]);
    expect(metConditionEdgeIds(nodes, edges, answers)).toEqual(new Set(["e-false"]));
  });

  it("highlights nothing when the child hasn't run for this message", () => {
    const answers = new Map<string, Record<string, unknown> | null | undefined>();
    expect(metConditionEdgeIds(nodes, edges, answers)).toEqual(new Set());
  });

  it("highlights nothing for an If node wrapping an Execute Query child", () => {
    const executeQueryChild = node("eq1", "execute_query", {}, "if1");
    const answers = new Map([["ga1", { response: "true" }]]);
    expect(metConditionEdgeIds([ifNode, executeQueryChild, trueTarget, falseTarget], edges, answers)).toEqual(new Set());
  });
});

describe("resolveLoopItemsArray", () => {
  const getAnswerDirect = node("ga1", "get_answer");
  const forEachDirect = node("fe1", "for_each", { loop_items: { key: "queries" } });
  const directEdges = [edge("e1", "ga1", "fe1", "default")];

  it("resolves the real array at loop_items.key from a directly-connected Get Answer's real answer", () => {
    const answers = new Map([["ga1", { queries: [{ q: "a" }, { q: "b" }], response: "true" }]]);
    expect(resolveLoopItemsArray(forEachDirect, [getAnswerDirect, forEachDirect], directEdges, answers)).toEqual([
      { q: "a" },
      { q: "b" },
    ]);
  });

  it("resolves via an If node's nested Get Answer child (indirect case)", () => {
    const ifNode = node("if1", "if_condition");
    const nestedGetAnswer = node("ga2", "get_answer", {}, "if1");
    const forEachIndirect = node("fe2", "for_each", { loop_items: { key: "items" } });
    const edges = [edge("e2", "if1", "fe2", "condition_true")];
    const answers = new Map([["ga2", { items: [1, 2, 3] }]]);
    expect(
      resolveLoopItemsArray(forEachIndirect, [ifNode, nestedGetAnswer, forEachIndirect], edges, answers)
    ).toEqual([1, 2, 3]);
  });

  it("returns null when no Loop Items key is configured", () => {
    const unconfigured = node("fe3", "for_each");
    expect(resolveLoopItemsArray(unconfigured, [getAnswerDirect, unconfigured], directEdges, new Map())).toBeNull();
  });

  it("returns null when no source node is found", () => {
    const disconnected = node("fe4", "for_each", { loop_items: { key: "queries" } });
    expect(resolveLoopItemsArray(disconnected, [getAnswerDirect, disconnected], [], new Map())).toBeNull();
  });

  it("returns null when the source hasn't run for this message yet", () => {
    expect(resolveLoopItemsArray(forEachDirect, [getAnswerDirect, forEachDirect], directEdges, new Map())).toBeNull();
  });

  it("returns null when the configured key isn't an array in the real answer", () => {
    const answers = new Map([["ga1", { queries: "not-an-array" }]]);
    expect(resolveLoopItemsArray(forEachDirect, [getAnswerDirect, forEachDirect], directEdges, answers)).toBeNull();
  });
});

describe("findEnclosingForEach", () => {
  const forEachNode = node("fe1", "for_each");

  it("finds a directly-nested ForEach", () => {
    const jsonExtraction = node("je1", "json_extraction", {}, "fe1");
    expect(findEnclosingForEach(jsonExtraction, [forEachNode, jsonExtraction])).toBe(forEachNode);
  });

  it("walks up through one or more Group containers to find the enclosing ForEach", () => {
    const group1 = node("g1", "group", {}, "fe1");
    const group2 = node("g2", "group", {}, "g1");
    const jsonExtraction = node("je1", "json_extraction", {}, "g2");
    const nodes = [forEachNode, group1, group2, jsonExtraction];
    expect(findEnclosingForEach(jsonExtraction, nodes)).toBe(forEachNode);
    // Also works one Group level up, and directly on the Group itself.
    const jsonExtractionInGroup1 = node("je2", "json_extraction", {}, "g1");
    expect(findEnclosingForEach(jsonExtractionInGroup1, [forEachNode, group1, jsonExtractionInGroup1])).toBe(forEachNode);
  });

  it("returns null for a top-level node (no parent at all)", () => {
    const topLevel = node("je1", "json_extraction");
    expect(findEnclosingForEach(topLevel, [topLevel])).toBeNull();
  });

  it("returns null when the walk hits a non-Group, non-ForEach ancestor first", () => {
    const ifNode = node("if1", "if_condition");
    const jsonExtraction = node("je1", "json_extraction", {}, "if1");
    expect(findEnclosingForEach(jsonExtraction, [ifNode, jsonExtraction])).toBeNull();
  });

  it("returns null when a chain of Groups never reaches a ForEach", () => {
    const group1 = node("g1", "group");
    const group2 = node("g2", "group", {}, "g1");
    const jsonExtraction = node("je1", "json_extraction", {}, "g2");
    expect(findEnclosingForEach(jsonExtraction, [group1, group2, jsonExtraction])).toBeNull();
  });
});

describe("resolveExtractedValue", () => {
  const getAnswerNode = node("ga1", "get_answer");
  const forEachNode = node("fe1", "for_each", { loop_items: { key: "queries" } });
  const forEachEdges = [edge("e1", "ga1", "fe1", "default")];
  const jsonExtractionNode = node("je1", "json_extraction", { extract_attribute: { key: "q" } }, "fe1");
  const allNodes = [getAnswerNode, forEachNode, jsonExtractionNode];
  const answers = new Map([["ga1", { queries: [{ q: "first" }, { q: "second" }] }]]);

  it("extracts the configured attribute from the item at the given iteration index", () => {
    expect(resolveExtractedValue(jsonExtractionNode, forEachNode, allNodes, forEachEdges, answers, 0)).toBe("first");
    expect(resolveExtractedValue(jsonExtractionNode, forEachNode, allNodes, forEachEdges, answers, 1)).toBe("second");
  });

  it("extracts correctly when the JSON Extraction node is nested inside a Group inside the ForEach (via findEnclosingForEach)", () => {
    const group = node("g1", "group", {}, "fe1");
    const nestedJsonExtraction = node("je3", "json_extraction", { extract_attribute: { key: "q" } }, "g1");
    const nodesWithGroup = [getAnswerNode, forEachNode, group, nestedJsonExtraction];
    const resolvedParent = findEnclosingForEach(nestedJsonExtraction, nodesWithGroup);
    expect(
      resolveExtractedValue(nestedJsonExtraction, resolvedParent ?? undefined, nodesWithGroup, forEachEdges, answers, 0)
    ).toBe("first");
  });

  it("returns undefined when there's no parent ForEach", () => {
    expect(resolveExtractedValue(jsonExtractionNode, undefined, allNodes, forEachEdges, answers, 0)).toBeUndefined();
  });

  it("returns undefined when the loop's items aren't resolved yet", () => {
    expect(resolveExtractedValue(jsonExtractionNode, forEachNode, allNodes, forEachEdges, new Map(), 0)).toBeUndefined();
  });

  it("returns undefined for an out-of-range iteration index", () => {
    expect(resolveExtractedValue(jsonExtractionNode, forEachNode, allNodes, forEachEdges, answers, 5)).toBeUndefined();
    expect(resolveExtractedValue(jsonExtractionNode, forEachNode, allNodes, forEachEdges, answers, -1)).toBeUndefined();
  });

  it("returns undefined when no attribute is configured", () => {
    const unconfigured = node("je2", "json_extraction", {}, "fe1");
    expect(resolveExtractedValue(unconfigured, forEachNode, allNodes, forEachEdges, answers, 0)).toBeUndefined();
  });

  it("returns undefined when the item at that index isn't an object", () => {
    const scalarAnswers = new Map([["ga1", { queries: ["a", "b"] }]]);
    expect(resolveExtractedValue(jsonExtractionNode, forEachNode, allNodes, forEachEdges, scalarAnswers, 0)).toBeUndefined();
  });

  it("returns undefined when the attribute isn't present on this particular item", () => {
    const missingKeyAnswers = new Map([["ga1", { queries: [{ other: "x" }] }]]);
    expect(resolveExtractedValue(jsonExtractionNode, forEachNode, allNodes, forEachEdges, missingKeyAnswers, 0)).toBeUndefined();
  });
});

describe("resolveCatalogFilterComparisonArray", () => {
  const getAnswerNode = node("ga1", "get_answer");
  const forEachNode = node("fe1", "for_each", { loop_items: { key: "queries" } });
  const jsonExtractionNode = node("je1", "json_extraction", { extract_attribute: { key: "ids" } }, "fe1");
  const catalogDataNode = node("cd1", "catalog_data", { filter: { enabled: true, field: "table_id", operator: "in" } });
  const allNodes = [getAnswerNode, forEachNode, jsonExtractionNode, catalogDataNode];
  const edges = [edge("e1", "ga1", "fe1", "default"), edge("e2", "cd1", "je1", "default")];
  const answers = new Map([["ga1", { queries: [{ ids: [3, 7] }, { ids: [9] }] }]]);

  it("resolves the JSON Extraction's current array value for the selected iteration (default index 0)", () => {
    expect(resolveCatalogFilterComparisonArray(catalogDataNode, allNodes, edges, answers, {})).toEqual([3, 7]);
  });

  it("respects a non-default selected iteration", () => {
    expect(resolveCatalogFilterComparisonArray(catalogDataNode, allNodes, edges, answers, { fe1: 1 })).toEqual([9]);
  });

  it("returns null when the Filter isn't enabled", () => {
    const disabled = node("cd2", "catalog_data", { filter: { enabled: false, field: "table_id", operator: "in" } });
    expect(resolveCatalogFilterComparisonArray(disabled, [...allNodes, disabled], edges, answers, {})).toBeNull();
  });

  it("returns null when the Filter has no field or operator configured", () => {
    const unconfigured = node("cd3", "catalog_data", { filter: { enabled: true } });
    expect(resolveCatalogFilterComparisonArray(unconfigured, [...allNodes, unconfigured], edges, answers, {})).toBeNull();
  });

  it("returns null when there's no connected JSON Extraction node", () => {
    expect(resolveCatalogFilterComparisonArray(catalogDataNode, allNodes, [edges[0]], answers, {})).toBeNull();
  });

  it("returns null when the JSON Extraction's current value isn't an array", () => {
    const scalarExtraction = node("je2", "json_extraction", { extract_attribute: { key: "q" } }, "fe1");
    const scalarAnswers = new Map([["ga1", { queries: [{ q: "not-a-list" }] }]]);
    const scalarEdges = [edge("e1", "ga1", "fe1", "default"), edge("e2", "cd1", "je2", "default")];
    expect(
      resolveCatalogFilterComparisonArray(catalogDataNode, [...allNodes, scalarExtraction], scalarEdges, scalarAnswers, {})
    ).toBeNull();
  });
});

describe("resolveCatalogDataContentAtIteration", () => {
  const getAnswerNode = node("ga1", "get_answer");
  const forEachNode = node("fe1", "for_each", { loop_items: { key: "queries" } });
  const jsonExtractionNode = node("je1", "json_extraction", { extract_attribute: { key: "ids" } }, "fe1");
  const catalogDataNode = node("cd1", "catalog_data", { filter: { enabled: true, field: "table_id", operator: "in" } });
  const allNodes = [getAnswerNode, forEachNode, jsonExtractionNode, catalogDataNode];
  const edges = [edge("e1", "ga1", "fe1", "default"), edge("e2", "cd1", "je1", "default")];
  const answers = new Map([["ga1", { queries: [{ ids: [1] }, { ids: [2] }] }]]);
  const catalogExport = { tables: [{ id: 1 }, { id: 2 }] };

  it("filters the export for the given iteration when Filter varies per iteration", () => {
    expect(resolveCatalogDataContentAtIteration(catalogDataNode, ["tables"], catalogExport, allNodes, edges, answers, 0)).toEqual({
      tables: [{ id: 1 }],
    });
    expect(resolveCatalogDataContentAtIteration(catalogDataNode, ["tables"], catalogExport, allNodes, edges, answers, 1)).toEqual({
      tables: [{ id: 2 }],
    });
  });

  it("returns the same unfiltered export every iteration when Filter is disabled", () => {
    const disabled = node("cd2", "catalog_data", { filter: { enabled: false } });
    expect(
      resolveCatalogDataContentAtIteration(disabled, ["tables"], catalogExport, [...allNodes, disabled], edges, answers, 0)
    ).toBe(catalogExport);
    expect(
      resolveCatalogDataContentAtIteration(disabled, ["tables"], catalogExport, [...allNodes, disabled], edges, answers, 1)
    ).toBe(catalogExport);
  });

  it("returns the unfiltered export when the Filter's field targets a different group", () => {
    const columnsFilter = node("cd3", "catalog_data", { filter: { enabled: true, field: "column_id", operator: "in" } });
    expect(
      resolveCatalogDataContentAtIteration(columnsFilter, ["tables"], catalogExport, [...allNodes, columnsFilter], edges, answers, 0)
    ).toBe(catalogExport);
  });

  it("returns the unfiltered export when there's no connected JSON Extraction node", () => {
    expect(resolveCatalogDataContentAtIteration(catalogDataNode, ["tables"], catalogExport, allNodes, [edges[0]], answers, 0)).toBe(
      catalogExport
    );
  });

  it("returns the unfiltered export when the Filter's field group isn't among the configured catalogGroups", () => {
    expect(
      resolveCatalogDataContentAtIteration(catalogDataNode, ["columns"], catalogExport, allNodes, edges, answers, 0)
    ).toBe(catalogExport);
  });
});

describe("catalogFilterFieldGroup", () => {
  it("maps each field key back to its group", () => {
    expect(catalogFilterFieldGroup("table_id")).toBe("tables");
    expect(catalogFilterFieldGroup("column_id")).toBe("columns");
    expect(catalogFilterFieldGroup("column_parent_table_id")).toBe("columns");
    expect(catalogFilterFieldGroup("relation_id")).toBe("relations");
    expect(catalogFilterFieldGroup("relation_from_table_id")).toBe("relations");
    expect(catalogFilterFieldGroup("relation_to_table_id")).toBe("relations");
    expect(catalogFilterFieldGroup("relation_from_or_to_table_id")).toBe("relations");
    expect(catalogFilterFieldGroup("ds_name")).toBe("ds");
    expect(catalogFilterFieldGroup("ds_database_name")).toBe("ds");
  });

  it("returns null for an unknown field key", () => {
    expect(catalogFilterFieldGroup("not_a_real_field")).toBeNull();
  });
});

describe("filterCatalogRecordsById", () => {
  const records = [{ id: 1 }, { id: 2 }, { id: 3 }];

  it("keeps only records whose id is in the comparison array for \"in\" (table_id/column_id/relation_id)", () => {
    expect(filterCatalogRecordsById(records, [1, 3], "in", "table_id")).toEqual([{ id: 1 }, { id: 3 }]);
  });

  it("keeps only records whose id is NOT in the comparison array for \"not_in\"", () => {
    expect(filterCatalogRecordsById(records, [1, 3], "not_in", "table_id")).toEqual([{ id: 2 }]);
  });

  it("compares ids as strings, so a numeric id matches its string equivalent", () => {
    expect(filterCatalogRecordsById(records, ["1", "3"], "in", "table_id")).toEqual([{ id: 1 }, { id: 3 }]);
  });

  it("column_parent_table_id compares the column's parent table id, not the column's own id", () => {
    const columns = [
      { id: 1, ds_table: 100 },
      { id: 2, ds_table: 200 },
      { id: 3, ds_table: 100 },
    ];
    expect(filterCatalogRecordsById(columns, [100], "in", "column_parent_table_id")).toEqual([
      { id: 1, ds_table: 100 },
      { id: 3, ds_table: 100 },
    ]);
  });

  it("relation_from_table_id and relation_to_table_id each compare only their own side", () => {
    const relations = [
      { id: 1, from_table_id: 10, to_table_id: 20 },
      { id: 2, from_table_id: 20, to_table_id: 10 },
    ];
    expect(filterCatalogRecordsById(relations, [10], "in", "relation_from_table_id")).toEqual([relations[0]]);
    expect(filterCatalogRecordsById(relations, [10], "in", "relation_to_table_id")).toEqual([relations[1]]);
  });

  it("relation_from_or_to_table_id matches if either side is in the set", () => {
    const relations = [
      { id: 1, from_table_id: 10, to_table_id: 20 },
      { id: 2, from_table_id: 30, to_table_id: 40 },
      { id: 3, from_table_id: 50, to_table_id: 10 },
    ];
    expect(filterCatalogRecordsById(relations, [10], "in", "relation_from_or_to_table_id")).toEqual([
      relations[0],
      relations[2],
    ]);
  });

  it("relation_from_or_to_table_id's \"not_in\" excludes a relation only when NEITHER side is in the set", () => {
    const relations = [
      { id: 1, from_table_id: 10, to_table_id: 20 }, // from matches -> "in", excluded from not_in
      { id: 2, from_table_id: 30, to_table_id: 40 }, // neither matches -> "not_in"
    ];
    expect(filterCatalogRecordsById(relations, [10], "not_in", "relation_from_or_to_table_id")).toEqual([relations[1]]);
  });
});

describe("summarizeCatalogRecord", () => {
  it("summarizes a table record", () => {
    expect(summarizeCatalogRecord("tables", { schema_name: "public", table_name: "orders" })).toBe("public.orders");
  });

  it("summarizes a column record, with and without a description", () => {
    expect(summarizeCatalogRecord("columns", { name: "id", data_type: "integer", description: "Primary key" })).toBe(
      "id (integer) — Primary key"
    );
    expect(summarizeCatalogRecord("columns", { name: "id", data_type: "integer", description: "" })).toBe("id (integer)");
  });

  it("summarizes a relation record", () => {
    expect(
      summarizeCatalogRecord("relations", {
        from_table_name: "orders",
        from_column_name: "customer_id",
        to_table_name: "customers",
        to_column_name: "id",
      })
    ).toBe("orders.customer_id → customers.id");
  });
});
