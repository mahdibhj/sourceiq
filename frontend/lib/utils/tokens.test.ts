import { describe, expect, it } from "vitest";
import { TOKEN_WARNING_THRESHOLD, estimateTokens, formatTokenCount } from "./tokens";

describe("estimateTokens", () => {
  it("is zero for empty text", () => {
    expect(estimateTokens("")).toBe(0);
  });

  it("estimates ~1 token per 4 characters", () => {
    expect(estimateTokens("abcd")).toBe(1);
    expect(estimateTokens("a".repeat(400))).toBe(100);
  });

  it("rounds up a partial token", () => {
    expect(estimateTokens("abcde")).toBe(2);
  });

  it("flags a large catalog-sized prompt above the warning threshold", () => {
    // ~53k tokens (the real decision-node case) is well over the threshold.
    expect(estimateTokens("x".repeat(212000))).toBeGreaterThan(TOKEN_WARNING_THRESHOLD);
  });
});

describe("formatTokenCount", () => {
  it("shows small counts verbatim", () => {
    expect(formatTokenCount(240)).toBe("240");
  });

  it("abbreviates thousands", () => {
    expect(formatTokenCount(53210)).toBe("53.2k");
  });
});
