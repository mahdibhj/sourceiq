import { PostgreSQL, StandardSQL } from "@codemirror/lang-sql";
import { format } from "sql-formatter";
import { describe, expect, it } from "vitest";

import { codeMirrorDialectFor, formatterLanguageFor } from "./dialects";

describe("dialects", () => {
  it("highlights an API datasource's DuckDB queries like PostgreSQL", () => {
    expect(codeMirrorDialectFor("duckdb")).toBe(PostgreSQL);
  });

  it("formats DuckDB with sql-formatter's own DuckDB grammar", () => {
    expect(formatterLanguageFor("duckdb")).toBe("duckdb");
    // The grammar really exists in the installed version: formatting works.
    expect(format("select o.id from api.orders o", { language: formatterLanguageFor("duckdb") })).toBe(
      "select\n  o.id\nfrom\n  api.orders o",
    );
  });

  it("falls back to neutral SQL for an unknown dialect", () => {
    expect(codeMirrorDialectFor("oracle")).toBe(StandardSQL);
    expect(formatterLanguageFor("oracle")).toBe("sql");
  });
});
