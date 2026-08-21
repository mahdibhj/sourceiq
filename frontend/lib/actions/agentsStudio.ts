"use server";

import { revalidatePath } from "next/cache";
import { ApiError, apiFetch } from "@/lib/api/client";
import type {
  AgentTestCase,
  AgentTestCaseInput,
  GraphProblem,
  RunTrace,
  TestRunResponse,
  WorkflowGraph,
  WorkflowGraphSaveInput,
  WorkflowListItem,
  WorkflowRunsResponse,
  WorkflowNodeAnswerStructureSuggestionInput,
  WorkflowNodeAnswerStructureSuggestionResult,
  WorkflowNodeConfigSuggestionInput,
  WorkflowNodeConfigSuggestionResult,
  AgentCharter,
  AgentCharterInput,
  AgentCharterEvalCase,
  AgentCharterEvalCaseInput,
  AgentCharterRunsResponse,
  AgentCharterVersion,
  AgentEscalation,
  AgentRunTrace,
  AgentToolInfo,
  WorkflowSecret,
  WorkflowStatus,
  WorkflowVersion,
  WorkflowVersionDetail,
} from "@/types/agentsStudio";

export type ActionResult<T> = { ok: true; data: T } | { ok: false; error: string };

function toError(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

export async function listWorkflows(projectId: number): Promise<ActionResult<WorkflowListItem[]>> {
  try {
    const workflows = await apiFetch<WorkflowListItem[]>(`/api/v1/projects/${projectId}/agent-workflows/`);
    return { ok: true, data: workflows };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load workflows.") };
  }
}

export async function createWorkflow(
  projectId: number,
  input: { name: string; description?: string }
): Promise<ActionResult<WorkflowListItem>> {
  try {
    const workflow = await apiFetch<WorkflowListItem>(`/api/v1/projects/${projectId}/agent-workflows/`, {
      method: "POST",
      body: JSON.stringify(input),
    });
    revalidatePath("/orgs", "layout");
    return { ok: true, data: workflow };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to create workflow.") };
  }
}

export async function updateWorkflow(
  workflowId: number,
  input: Partial<{ name: string; description: string; status: WorkflowStatus; is_template: boolean }>
): Promise<ActionResult<WorkflowListItem>> {
  try {
    const workflow = await apiFetch<WorkflowListItem>(`/api/v1/agent-workflows/${workflowId}/`, {
      method: "PATCH",
      body: JSON.stringify(input),
    });
    revalidatePath("/orgs", "layout");
    return { ok: true, data: workflow };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to update workflow.") };
  }
}

export async function deleteWorkflow(workflowId: number): Promise<ActionResult<null>> {
  try {
    await apiFetch<null>(`/api/v1/agent-workflows/${workflowId}/`, { method: "DELETE" });
    revalidatePath("/orgs", "layout");
    return { ok: true, data: null };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to delete workflow.") };
  }
}

export async function duplicateWorkflow(workflowId: number): Promise<ActionResult<WorkflowListItem>> {
  try {
    const workflow = await apiFetch<WorkflowListItem>(`/api/v1/agent-workflows/${workflowId}/duplicate/`, {
      method: "POST",
    });
    revalidatePath("/orgs", "layout");
    return { ok: true, data: workflow };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to duplicate workflow.") };
  }
}

export async function getWorkflowGraph(workflowId: number): Promise<ActionResult<WorkflowGraph>> {
  try {
    const graph = await apiFetch<WorkflowGraph>(`/api/v1/agent-workflows/${workflowId}/graph/`);
    return { ok: true, data: graph };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load workflow graph.") };
  }
}

export async function saveWorkflowGraph(
  workflowId: number,
  input: WorkflowGraphSaveInput
): Promise<ActionResult<WorkflowGraph>> {
  try {
    const graph = await apiFetch<WorkflowGraph>(`/api/v1/agent-workflows/${workflowId}/graph/`, {
      method: "PUT",
      body: JSON.stringify(input),
    });
    return { ok: true, data: graph };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to save workflow graph — check for cycles or dangling edges.") };
  }
}

export async function validateWorkflowGraph(
  workflowId: number,
  input: WorkflowGraphSaveInput
): Promise<ActionResult<GraphProblem[]>> {
  try {
    const result = await apiFetch<{ problems: GraphProblem[] }>(
      `/api/v1/agent-workflows/${workflowId}/graph/validate/`,
      { method: "POST", body: JSON.stringify(input) }
    );
    return { ok: true, data: result.problems };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to validate workflow graph.") };
  }
}

export async function testRunWorkflow(
  workflowId: number,
  input: { input: string; datasource_id: number }
): Promise<ActionResult<TestRunResponse>> {
  try {
    const result = await apiFetch<TestRunResponse>(`/api/v1/agent-workflows/${workflowId}/test-run/`, {
      method: "POST",
      body: JSON.stringify(input),
    });
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to start the test run.") };
  }
}

export async function listWorkflowRuns(workflowId: number): Promise<ActionResult<WorkflowRunsResponse>> {
  try {
    const result = await apiFetch<WorkflowRunsResponse>(`/api/v1/agent-workflows/${workflowId}/runs/`);
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load runs.") };
  }
}

export async function cancelRun(
  workflowId: number,
  runId: number
): Promise<ActionResult<{ id: number; status: string }>> {
  try {
    const result = await apiFetch<{ id: number; status: string }>(
      `/api/v1/agent-workflows/${workflowId}/runs/${runId}/cancel/`,
      { method: "POST" }
    );
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to cancel the run.") };
  }
}

export async function getRunTrace(workflowId: number, runId: number): Promise<ActionResult<RunTrace>> {
  try {
    const result = await apiFetch<RunTrace>(`/api/v1/agent-workflows/${workflowId}/runs/${runId}/trace/`);
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load the run trace.") };
  }
}

export async function listTestCases(workflowId: number): Promise<ActionResult<AgentTestCase[]>> {
  try {
    const result = await apiFetch<AgentTestCase[]>(`/api/v1/agent-workflows/${workflowId}/test-cases/`);
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load test cases.") };
  }
}

export async function createTestCase(
  workflowId: number,
  input: AgentTestCaseInput
): Promise<ActionResult<AgentTestCase>> {
  try {
    const result = await apiFetch<AgentTestCase>(`/api/v1/agent-workflows/${workflowId}/test-cases/`, {
      method: "POST",
      body: JSON.stringify(input),
    });
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to create the test case.") };
  }
}

export async function deleteTestCase(workflowId: number, id: number): Promise<ActionResult<null>> {
  try {
    await apiFetch<null>(`/api/v1/agent-workflows/${workflowId}/test-cases/${id}/`, { method: "DELETE" });
    return { ok: true, data: null };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to delete the test case.") };
  }
}

export async function runTestCase(workflowId: number, id: number): Promise<ActionResult<AgentTestCase>> {
  try {
    const result = await apiFetch<AgentTestCase>(`/api/v1/agent-workflows/${workflowId}/test-cases/${id}/run/`, {
      method: "POST",
    });
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to run the test case.") };
  }
}

export async function planAgent(
  projectId: number,
  input: { objective: string; datasource_id: number; granted_tools?: string[] }
): Promise<ActionResult<WorkflowListItem>> {
  try {
    const result = await apiFetch<WorkflowListItem>(`/api/v1/projects/${projectId}/plan-agent/`, {
      method: "POST",
      body: JSON.stringify(input),
    });
    revalidatePath("/orgs", "layout");
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to plan the agent.") };
  }
}

export async function listAgentTools(projectId: number): Promise<ActionResult<AgentToolInfo[]>> {
  try {
    const result = await apiFetch<AgentToolInfo[]>(`/api/v1/projects/${projectId}/agent-tools/`);
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load tools.") };
  }
}

export async function listCharters(projectId: number): Promise<ActionResult<AgentCharter[]>> {
  try {
    const result = await apiFetch<AgentCharter[]>(`/api/v1/projects/${projectId}/agent-charters/`);
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load charters.") };
  }
}

export async function createCharter(
  projectId: number,
  input: AgentCharterInput
): Promise<ActionResult<AgentCharter>> {
  try {
    const result = await apiFetch<AgentCharter>(`/api/v1/projects/${projectId}/agent-charters/`, {
      method: "POST",
      body: JSON.stringify(input),
    });
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to create the charter.") };
  }
}

export async function updateCharter(
  projectId: number,
  id: number,
  input: Partial<AgentCharterInput>
): Promise<ActionResult<AgentCharter>> {
  try {
    const result = await apiFetch<AgentCharter>(`/api/v1/projects/${projectId}/agent-charters/${id}/`, {
      method: "PATCH",
      body: JSON.stringify(input),
    });
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to update the charter.") };
  }
}

export async function deleteCharter(projectId: number, id: number): Promise<ActionResult<null>> {
  try {
    await apiFetch<null>(`/api/v1/projects/${projectId}/agent-charters/${id}/`, { method: "DELETE" });
    return { ok: true, data: null };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to delete the charter.") };
  }
}

export async function listCharterVersions(
  projectId: number,
  id: number
): Promise<ActionResult<AgentCharterVersion[]>> {
  try {
    const result = await apiFetch<AgentCharterVersion[]>(
      `/api/v1/projects/${projectId}/agent-charters/${id}/versions/`
    );
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load charter versions.") };
  }
}

export async function runCharter(projectId: number, id: number): Promise<ActionResult<{ run_id: number; status: string }>> {
  try {
    const result = await apiFetch<{ run_id: number; status: string }>(
      `/api/v1/projects/${projectId}/agent-charters/${id}/run/`,
      { method: "POST" }
    );
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to launch the run.") };
  }
}

export async function listCharterRuns(
  projectId: number,
  id: number
): Promise<ActionResult<AgentCharterRunsResponse>> {
  try {
    const result = await apiFetch<AgentCharterRunsResponse>(
      `/api/v1/projects/${projectId}/agent-charters/${id}/runs/`
    );
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load runs.") };
  }
}

export async function getAutonomousRunTrace(
  projectId: number,
  runId: number
): Promise<ActionResult<AgentRunTrace>> {
  try {
    const result = await apiFetch<AgentRunTrace>(`/api/v1/projects/${projectId}/agent-runs/${runId}/trace/`);
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load the run trace.") };
  }
}

// --- Charter eval harness — the non-regression suite of a charter.

function evalCasesUrl(projectId: number, charterId: number) {
  return `/api/v1/projects/${projectId}/agent-charters/${charterId}/eval-cases/`;
}

export async function listCharterEvalCases(
  projectId: number,
  charterId: number
): Promise<ActionResult<AgentCharterEvalCase[]>> {
  try {
    const result = await apiFetch<AgentCharterEvalCase[]>(evalCasesUrl(projectId, charterId));
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load the eval cases.") };
  }
}

export async function createCharterEvalCase(
  projectId: number,
  charterId: number,
  input: AgentCharterEvalCaseInput
): Promise<ActionResult<AgentCharterEvalCase>> {
  try {
    const result = await apiFetch<AgentCharterEvalCase>(evalCasesUrl(projectId, charterId), {
      method: "POST",
      body: JSON.stringify(input),
    });
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to create the eval case.") };
  }
}

export async function updateCharterEvalCase(
  projectId: number,
  charterId: number,
  caseId: number,
  input: AgentCharterEvalCaseInput
): Promise<ActionResult<AgentCharterEvalCase>> {
  try {
    const result = await apiFetch<AgentCharterEvalCase>(`${evalCasesUrl(projectId, charterId)}${caseId}/`, {
      method: "PATCH",
      body: JSON.stringify(input),
    });
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to update the eval case.") };
  }
}

export async function deleteCharterEvalCase(
  projectId: number,
  charterId: number,
  caseId: number
): Promise<ActionResult<null>> {
  try {
    await apiFetch<null>(`${evalCasesUrl(projectId, charterId)}${caseId}/`, { method: "DELETE" });
    return { ok: true, data: null };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to delete the eval case.") };
  }
}

export async function runCharterEvalCase(
  projectId: number,
  charterId: number,
  caseId: number
): Promise<ActionResult<AgentCharterEvalCase>> {
  try {
    const result = await apiFetch<AgentCharterEvalCase>(`${evalCasesUrl(projectId, charterId)}${caseId}/run/`, {
      method: "POST",
    });
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to run the eval case.") };
  }
}

export async function runAllCharterEvalCases(
  projectId: number,
  charterId: number
): Promise<ActionResult<AgentCharterEvalCase[]>> {
  try {
    const result = await apiFetch<AgentCharterEvalCase[]>(`${evalCasesUrl(projectId, charterId)}run-all/`, {
      method: "POST",
    });
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to run the eval suite.") };
  }
}

export async function listEscalations(projectId: number): Promise<ActionResult<AgentEscalation[]>> {
  try {
    const result = await apiFetch<AgentEscalation[]>(`/api/v1/projects/${projectId}/agent-escalations/`);
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load escalations.") };
  }
}

export async function cancelAutonomousRun(projectId: number, runId: number): Promise<ActionResult<null>> {
  try {
    await apiFetch<null>(`/api/v1/projects/${projectId}/agent-runs/${runId}/cancel/`, { method: "POST" });
    return { ok: true, data: null };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to cancel the run.") };
  }
}

export async function resumeAutonomousRun(
  projectId: number,
  runId: number,
  answer: string
): Promise<ActionResult<null>> {
  try {
    await apiFetch<null>(`/api/v1/projects/${projectId}/agent-runs/${runId}/resume/`, {
      method: "POST",
      body: JSON.stringify({ answer }),
    });
    return { ok: true, data: null };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to resume the run.") };
  }
}

export async function listSecrets(projectId: number): Promise<ActionResult<WorkflowSecret[]>> {
  try {
    const result = await apiFetch<WorkflowSecret[]>(`/api/v1/projects/${projectId}/agent-secrets/`);
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load secrets.") };
  }
}

export async function createSecret(
  projectId: number,
  input: { name: string; value: string }
): Promise<ActionResult<WorkflowSecret>> {
  try {
    const result = await apiFetch<WorkflowSecret>(`/api/v1/projects/${projectId}/agent-secrets/`, {
      method: "POST",
      body: JSON.stringify(input),
    });
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to save the secret.") };
  }
}

export async function deleteSecret(projectId: number, id: number): Promise<ActionResult<null>> {
  try {
    await apiFetch<null>(`/api/v1/projects/${projectId}/agent-secrets/${id}/`, { method: "DELETE" });
    return { ok: true, data: null };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to delete the secret.") };
  }
}

export async function listWorkflowTemplates(projectId: number): Promise<ActionResult<WorkflowListItem[]>> {
  try {
    const result = await apiFetch<WorkflowListItem[]>(
      `/api/v1/projects/${projectId}/agent-workflow-templates/`
    );
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load templates.") };
  }
}

export async function createFromTemplate(
  projectId: number,
  templateId: number
): Promise<ActionResult<WorkflowListItem>> {
  try {
    const result = await apiFetch<WorkflowListItem>(
      `/api/v1/projects/${projectId}/agent-workflow-templates/${templateId}/create/`,
      { method: "POST" }
    );
    revalidatePath("/orgs", "layout");
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to create from template.") };
  }
}

export async function listWorkflowVersions(workflowId: number): Promise<ActionResult<WorkflowVersion[]>> {
  try {
    const result = await apiFetch<WorkflowVersion[]>(`/api/v1/agent-workflows/${workflowId}/versions/`);
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load versions.") };
  }
}

export async function createWorkflowVersion(
  workflowId: number,
  input: { label?: string }
): Promise<ActionResult<WorkflowVersion>> {
  try {
    const result = await apiFetch<WorkflowVersion>(`/api/v1/agent-workflows/${workflowId}/versions/`, {
      method: "POST",
      body: JSON.stringify(input),
    });
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to save the version.") };
  }
}

export async function getWorkflowVersion(
  workflowId: number,
  versionId: number
): Promise<ActionResult<WorkflowVersionDetail>> {
  try {
    const result = await apiFetch<WorkflowVersionDetail>(
      `/api/v1/agent-workflows/${workflowId}/versions/${versionId}/`
    );
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load the version.") };
  }
}

export async function restoreWorkflowVersion(
  workflowId: number,
  versionId: number
): Promise<ActionResult<WorkflowGraph>> {
  try {
    const result = await apiFetch<WorkflowGraph>(
      `/api/v1/agent-workflows/${workflowId}/versions/${versionId}/restore/`,
      { method: "POST" }
    );
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to restore the version.") };
  }
}

export async function suggestNodeConfig(
  workflowId: number,
  input: WorkflowNodeConfigSuggestionInput
): Promise<ActionResult<WorkflowNodeConfigSuggestionResult>> {
  try {
    const result = await apiFetch<WorkflowNodeConfigSuggestionResult>(
      `/api/v1/agent-workflows/${workflowId}/suggest-node-config/`,
      { method: "POST", body: JSON.stringify(input) }
    );
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to get an AI config proposal.") };
  }
}

export async function suggestAnswerStructure(
  workflowId: number,
  input: WorkflowNodeAnswerStructureSuggestionInput
): Promise<ActionResult<WorkflowNodeAnswerStructureSuggestionResult>> {
  try {
    const result = await apiFetch<WorkflowNodeAnswerStructureSuggestionResult>(
      `/api/v1/agent-workflows/${workflowId}/suggest-answer-structure/`,
      { method: "POST", body: JSON.stringify(input) }
    );
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to get an AI structure proposal.") };
  }
}
