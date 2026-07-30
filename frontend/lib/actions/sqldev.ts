"use server";

import { revalidatePath } from "next/cache";
import { ApiError, apiFetch } from "@/lib/api/client";
import type { Paginated } from "@/lib/api/types";
import type { DocInsight } from "@/types/knowledge";
import type { QueryExec, QueryExecLineage, QueryExecListItem } from "@/types/sqldev";

export type ActionResult<T> = { ok: true; data: T } | { ok: false; error: string };

function toError(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

export async function listQueryExecs(
  projectId: number,
  options?: { archived?: boolean }
): Promise<ActionResult<QueryExecListItem[]>> {
  try {
    const qs = options?.archived ? "?archived=true" : "";
    const page = await apiFetch<Paginated<QueryExecListItem>>(`/api/v1/projects/${projectId}/query-execs/${qs}`);
    return { ok: true, data: page.results };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load queries.") };
  }
}

export async function createQueryExec(
  projectId: number,
  input: { datasource: number; prompt: string; llm_provider?: string }
): Promise<ActionResult<QueryExec>> {
  try {
    const queryExec = await apiFetch<QueryExec>(`/api/v1/projects/${projectId}/query-execs/`, {
      method: "POST",
      body: JSON.stringify(input),
    });
    revalidatePath("/orgs", "layout");
    return { ok: true, data: queryExec };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to create query.") };
  }
}

export async function getQueryExec(queryExecId: number): Promise<ActionResult<QueryExec>> {
  try {
    const queryExec = await apiFetch<QueryExec>(`/api/v1/query-execs/${queryExecId}/`);
    return { ok: true, data: queryExec };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load query.") };
  }
}

export async function updateQueryExec(
  queryExecId: number,
  input: Partial<Pick<QueryExec, "source_sql" | "relevant_tables">>
): Promise<ActionResult<QueryExec>> {
  try {
    const queryExec = await apiFetch<QueryExec>(`/api/v1/query-execs/${queryExecId}/`, {
      method: "PATCH",
      body: JSON.stringify(input),
    });
    revalidatePath("/orgs", "layout");
    return { ok: true, data: queryExec };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to update query.") };
  }
}

export async function deleteQueryExec(queryExecId: number): Promise<ActionResult<null>> {
  try {
    await apiFetch<null>(`/api/v1/query-execs/${queryExecId}/`, { method: "DELETE" });
    revalidatePath("/orgs", "layout");
    return { ok: true, data: null };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to delete query.") };
  }
}

export async function chatQueryExec(queryExecId: number, message?: string): Promise<ActionResult<QueryExec>> {
  try {
    const queryExec = await apiFetch<QueryExec>(`/api/v1/query-execs/${queryExecId}/chat/`, {
      method: "POST",
      body: JSON.stringify({ message }),
    });
    return { ok: true, data: queryExec };
  } catch (error) {
    return { ok: false, error: toError(error, "The AI couldn't generate SQL for this message.") };
  }
}

export async function suggestQueryExecTables(queryExecId: number): Promise<ActionResult<QueryExec>> {
  try {
    const queryExec = await apiFetch<QueryExec>(`/api/v1/query-execs/${queryExecId}/suggest-tables/`, {
      method: "POST",
    });
    return { ok: true, data: queryExec };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to suggest relevant tables.") };
  }
}

/** The client-documentation insights this worksheet's next prompt will carry —
 * the same set the agent injects, listed in the worksheet's right rail so a
 * human can see which documented rules are shaping the SQL. */
export async function listQueryExecRelatedKnowledge(queryExecId: number): Promise<ActionResult<DocInsight[]>> {
  try {
    const insights = await apiFetch<DocInsight[]>(`/api/v1/query-execs/${queryExecId}/related-knowledge/`);
    return { ok: true, data: insights };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load related knowledge.") };
  }
}

/** The catalogued source tables the worksheet's current SQL reads — parsed
 * server-side, never executed. */
export async function getQueryExecLineage(queryExecId: number): Promise<ActionResult<QueryExecLineage>> {
  try {
    const lineage = await apiFetch<QueryExecLineage>(`/api/v1/query-execs/${queryExecId}/lineage/`);
    return { ok: true, data: lineage };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load the tables this query reads.") };
  }
}

export async function previewQueryExec(queryExecId: number): Promise<ActionResult<QueryExec>> {
  try {
    const queryExec = await apiFetch<QueryExec>(`/api/v1/query-execs/${queryExecId}/preview/`, { method: "POST" });
    return { ok: true, data: queryExec };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to run the preview.") };
  }
}

export async function finalizeQueryExec(queryExecId: number): Promise<ActionResult<QueryExec>> {
  try {
    const queryExec = await apiFetch<QueryExec>(`/api/v1/query-execs/${queryExecId}/finalize/`, { method: "POST" });
    return { ok: true, data: queryExec };
  } catch (error) {
    return { ok: false, error: toError(error, "Run a successful preview against the current SQL first.") };
  }
}

export async function archiveQueryExec(queryExecId: number): Promise<ActionResult<QueryExec>> {
  try {
    const queryExec = await apiFetch<QueryExec>(`/api/v1/query-execs/${queryExecId}/archive/`, { method: "POST" });
    revalidatePath("/orgs", "layout");
    return { ok: true, data: queryExec };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to archive worksheet.") };
  }
}

export async function unarchiveQueryExec(queryExecId: number): Promise<ActionResult<QueryExec>> {
  try {
    const queryExec = await apiFetch<QueryExec>(`/api/v1/query-execs/${queryExecId}/unarchive/`, { method: "POST" });
    revalidatePath("/orgs", "layout");
    return { ok: true, data: queryExec };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to unarchive worksheet.") };
  }
}
