import { describe, expect, it } from "vitest";
import type { DsTableSummary } from "@/types/catalog";
import { diffSourceAndCatalog, introspectionRequest } from "./diff";

function table(id: number, schema: string, name: string, parent: string | null = null): DsTableSummary {
  return {
    id,
    datasource: 1,
    schema_name: schema,
    table_name: name,
    row_count: null,
    is_documented: false,
    table_role: "unknown",
    documentation_status: "not_started",
    api_source: parent === null ? null : { endpoint: "orders", path: "/orders", json_path: "lines", parent },
    created_at: "",
    updated_at: "",
  };
}

const PREVIEW = [
  { schema_name: "public", tables: ["orders", "customers", "invoices"] },
  { schema_name: "sales", tables: ["targets"] },
];

describe("diffSourceAndCatalog", () => {
  const tables = [
    table(1, "public", "orders"),
    table(2, "public", "legacy"),
    table(3, "public", "orders__lines", "public.orders"),
  ];

  it("splits the source and the catalog into new, catalogued, missing and derived", () => {
    const diff = diffSourceAndCatalog(PREVIEW, tables);
    expect(diff.newObjects).toEqual([
      { schema_name: "public", table_name: "customers" },
      { schema_name: "public", table_name: "invoices" },
      { schema_name: "sales", table_name: "targets" },
    ]);
    expect(diff.catalogued.map((t) => t.id)).toEqual([1]);
    expect(diff.missing.map((t) => t.id)).toEqual([2]);
    // An API child table is never reported missing.
    expect(diff.derived.map((t) => t.id)).toEqual([3]);
  });

  it("matches on schema and name together", () => {
    const diff = diffSourceAndCatalog(PREVIEW, [table(1, "sales", "orders")]);
    expect(diff.missing.map((t) => t.id)).toEqual([1]);
    expect(diff.newObjects).toContainEqual({ schema_name: "public", table_name: "orders" });
  });

  it("handles an empty source and an empty catalog", () => {
    expect(diffSourceAndCatalog([], [])).toEqual({ newObjects: [], catalogued: [], missing: [], derived: [] });
  });
});

describe("introspectionRequest", () => {
  it("keeps what is still in the source, adds the selection and leaves the missing out", () => {
    const diff = diffSourceAndCatalog(PREVIEW, [table(1, "public", "orders"), table(2, "public", "legacy")]);
    const request = introspectionRequest(diff, [
      { schema_name: "sales", table_name: "targets" },
      { schema_name: "public", table_name: "orders" },
    ]);
    expect(request).toEqual([
      { schema_name: "public", table_name: "orders" },
      { schema_name: "sales", table_name: "targets" },
    ]);
  });
});
