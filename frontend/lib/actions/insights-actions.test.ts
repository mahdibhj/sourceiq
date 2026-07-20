import { beforeEach, describe, expect, it, vi } from "vitest";

const mockApiFetch = vi.fn();

vi.mock("@/lib/api/client", () => {
  class ApiError extends Error {
    status: number;
    constructor(status: number, detail: string) {
      super(detail);
      this.status = status;
    }
  }
  return { ApiError, apiFetch: (...args: unknown[]) => mockApiFetch(...args) };
});

import { ApiError } from "@/lib/api/client";
import { getProjectLineage } from "./lineage";
import {
  createQualityRule,
  deleteQualityRule,
  getProjectQuality,
  getQualityChecks,
  runDatasourceQualityChecks,
  runQualityRule,
  updateQualityRule,
} from "./quality";
import { listProjectRelations } from "./relationships";

describe("Quality / Relationships / Lineage actions", () => {
  beforeEach(() => {
    mockApiFetch.mockReset();
    mockApiFetch.mockResolvedValue({});
  });

  it("repeats ?datasource= for each selected datasource on the quality endpoint", async () => {
    await getProjectQuality(5);
    expect(mockApiFetch).toHaveBeenLastCalledWith("/api/v1/projects/5/quality/");
    await getProjectQuality(5, [1, 3]);
    expect(mockApiFetch).toHaveBeenLastCalledWith("/api/v1/projects/5/quality/?datasource=1&datasource=3");
  });

  it("calls the quality rule and check endpoints", async () => {
    await getQualityChecks(5, [2]);
    expect(mockApiFetch).toHaveBeenLastCalledWith("/api/v1/projects/5/quality-checks/?datasource=2");
    const input = {
      ds_table: 11,
      column: 101,
      rule_type: "not_null" as const,
      params: {},
      severity: "warning" as const,
      is_enabled: true,
      description: "",
    };
    await createQualityRule(5, input);
    expect(mockApiFetch).toHaveBeenLastCalledWith("/api/v1/projects/5/quality-rules/", {
      method: "POST",
      body: JSON.stringify(input),
    });
    await updateQualityRule(7, { is_enabled: false });
    expect(mockApiFetch).toHaveBeenLastCalledWith("/api/v1/quality-rules/7/", {
      method: "PATCH",
      body: JSON.stringify({ is_enabled: false }),
    });
    await deleteQualityRule(7);
    expect(mockApiFetch).toHaveBeenLastCalledWith("/api/v1/quality-rules/7/", { method: "DELETE" });
    await runQualityRule(7);
    expect(mockApiFetch).toHaveBeenLastCalledWith("/api/v1/quality-rules/7/run/", { method: "POST" });
    await runDatasourceQualityChecks(3);
    expect(mockApiFetch).toHaveBeenLastCalledWith("/api/v1/datasources/3/quality-checks/run/", { method: "POST" });
  });

  it("returns a rule refusal as an error result", async () => {
    mockApiFetch.mockRejectedValue(new ApiError(400, "params: pattern is required."));
    expect(await createQualityRule(5, {} as never)).toEqual({ ok: false, error: "params: pattern is required." });
  });

  it("maps the relationship filters onto the backend query parameters", async () => {
    mockApiFetch.mockResolvedValue([]);
    await listProjectRelations(5);
    expect(mockApiFetch).toHaveBeenLastCalledWith("/api/v1/projects/5/relations/");
    await listProjectRelations(5, { datasourceId: 2, review: "to_review", source: "generated" });
    expect(mockApiFetch).toHaveBeenLastCalledWith(
      "/api/v1/projects/5/relations/?datasource=2&validated=false&source=generated"
    );
    await listProjectRelations(5, { review: "validated" });
    expect(mockApiFetch).toHaveBeenLastCalledWith("/api/v1/projects/5/relations/?validated=true");
  });

  it("reads the project lineage", async () => {
    await getProjectLineage(5);
    expect(mockApiFetch).toHaveBeenLastCalledWith("/api/v1/projects/5/lineage/");
  });

  it("returns the API error message instead of throwing", async () => {
    mockApiFetch.mockRejectedValue(new ApiError(404, "Not found."));
    expect(await getProjectLineage(5)).toEqual({ ok: false, error: "Not found." });
  });
});
