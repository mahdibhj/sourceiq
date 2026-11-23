import { describe, expect, it } from "vitest";
import { safeNextPath } from "./safe-next";

describe("safeNextPath", () => {
  it("keeps same-origin paths", () => {
    expect(safeNextPath("/orgs/acme/projects/3?tab=catalog#x")).toBe("/orgs/acme/projects/3?tab=catalog#x");
    expect(safeNextPath("/")).toBe("/");
  });

  it.each([
    "https://evil.example",
    "//evil.example",
    "/\\evil.example",
    "/\t/evil.example",
    "\\\\evil.example",
    "javascript:alert(document.domain)",
    "JaVaScRiPt:alert(1)",
    "data:text/html,<script>alert(1)</script>",
    "evil.example",
    "",
    undefined,
    ["/a"],
  ])("refuses %s", (value) => {
    expect(safeNextPath(value)).toBe("/");
  });

  it("keeps an encoded double slash on the same origin", () => {
    expect(safeNextPath("/%2F%2Fevil.example")).toBe("/%2F%2Fevil.example");
  });
});
