import { describe, expect, it } from "vitest";
import { mergeOrder } from "./mergeOrder";

describe("mergeOrder", () => {
  it("keeps stored order for ids still live", () => {
    expect(mergeOrder(["3", "1", "2"], ["1", "2", "3"])).toEqual(["3", "1", "2"]);
  });

  it("drops stale ids no longer present in the live set", () => {
    expect(mergeOrder(["3", "1", "2"], ["1", "3"])).toEqual(["3", "1"]);
  });

  it("appends live ids not yet in the stored order, in their given order", () => {
    expect(mergeOrder(["2"], ["1", "2", "3"])).toEqual(["2", "1", "3"]);
  });

  it("returns live ids as-is when stored order is empty", () => {
    expect(mergeOrder([], ["1", "2", "3"])).toEqual(["1", "2", "3"]);
  });

  it("returns an empty array when there are no live ids", () => {
    expect(mergeOrder(["1", "2"], [])).toEqual([]);
  });
});
