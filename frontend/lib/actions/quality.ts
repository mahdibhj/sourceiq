"use server";

import { ApiError, apiFetch } from "@/lib/api/client";
import type {
  QualityCheckResult,
  QualityChecks,
  QualityReportWithChecks,
  QualityRule,
  QualityRuleInput,
  QualityRuleUpdate,
} from "@/types/quality";

export type ActionResult<T> = { ok: true; data: T } | { ok: false; error: string };

function toError(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

/** Quality & Integrity findings, optionally narrowed to some datasources
 * (`?datasource=` repeated — none means every datasource of the project). */
export async function getProjectQuality(
  projectId: number,
  datasourceIds: number[] = []
): Promise<ActionResult<QualityReportWithChecks>> {
  const params = new URLSearchParams();
  for (const id of datasourceIds) params.append("datasource", String(id));
  const query = params.toString();
  try {
    const report = await apiFetch<QualityReportWithChecks>(
      `/api/v1/projects/${projectId}/quality/${query ? `?${query}` : ""}`
    );
    return { ok: true, data: report };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load quality findings.") };
  }
}

function datasourceQuery(datasourceIds: number[]): string {
  const params = new URLSearchParams();
  for (const id of datasourceIds) params.append("datasource", String(id));
  const query = params.toString();
  return query ? `?${query}` : "";
}

/** Configured rules (each with its latest result) and every relation's
 * referential-integrity status, optionally narrowed to some datasources. */
export async function getQualityChecks(
  projectId: number,
  datasourceIds: number[] = []
): Promise<ActionResult<QualityChecks>> {
  try {
    const checks = await apiFetch<QualityChecks>(
      `/api/v1/projects/${projectId}/quality-checks/${datasourceQuery(datasourceIds)}`
    );
    return { ok: true, data: checks };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load quality checks.") };
  }
}

export async function createQualityRule(
  projectId: number,
  input: QualityRuleInput
): Promise<ActionResult<QualityRule>> {
  try {
    const rule = await apiFetch<QualityRule>(`/api/v1/projects/${projectId}/quality-rules/`, {
      method: "POST",
      body: JSON.stringify(input),
    });
    return { ok: true, data: rule };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to create the rule.") };
  }
}

export async function updateQualityRule(
  ruleId: number,
  input: QualityRuleUpdate
): Promise<ActionResult<QualityRule>> {
  try {
    const rule = await apiFetch<QualityRule>(`/api/v1/quality-rules/${ruleId}/`, {
      method: "PATCH",
      body: JSON.stringify(input),
    });
    return { ok: true, data: rule };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to update the rule.") };
  }
}

export async function deleteQualityRule(ruleId: number): Promise<ActionResult<null>> {
  try {
    await apiFetch(`/api/v1/quality-rules/${ruleId}/`, { method: "DELETE" });
    return { ok: true, data: null };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to delete the rule.") };
  }
}

/** Runs one rule now — synchronous, returns its fresh result. */
export async function runQualityRule(ruleId: number): Promise<ActionResult<QualityCheckResult>> {
  try {
    const result = await apiFetch<QualityCheckResult>(`/api/v1/quality-rules/${ruleId}/run/`, { method: "POST" });
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to run the rule.") };
  }
}

/** Queues every enabled rule and checkable orphan check of a datasource. */
export async function runDatasourceQualityChecks(
  datasourceId: number
): Promise<ActionResult<{ status: string; rule_count: number }>> {
  try {
    const queued = await apiFetch<{ status: string; rule_count: number }>(
      `/api/v1/datasources/${datasourceId}/quality-checks/run/`,
      { method: "POST" }
    );
    return { ok: true, data: queued };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to start the checks.") };
  }
}
