import { describe, expect, it } from "vitest";
import { queryExecName, queryExecNameWithDatasource } from "./query-exec-name";

describe("queryExecName", () => {
  it("names a worksheet 'Query n' from its table_seq, like the backend", () => {
    expect(queryExecName({ table_seq: 3 })).toBe("Query 3");
  });

  it("falls back to the id before the detail has loaded", () => {
    expect(queryExecName(undefined, 42)).toBe("Query #42");
    expect(queryExecName(null)).toBe("Query");
  });
});

describe("queryExecNameWithDatasource", () => {
  it("adds the datasource the number counts within", () => {
    expect(queryExecNameWithDatasource({ table_seq: 1, datasource_name: "Sales DB" })).toBe("Query 1 - Sales DB");
  });

  it("stays the bare name without a datasource", () => {
    expect(queryExecNameWithDatasource({ table_seq: 2 })).toBe("Query 2");
  });
});
