import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  type ActionResult,
  createWorkflow,
  deleteWorkflow,
  duplicateWorkflow,
  getWorkflowGraph,
  listWorkflows,
  cancelAutonomousRun,
  cancelRun,
  createCharter,
  createCharterEvalCase,
  createFromTemplate,
  createSecret,
  createTestCase,
  createWorkflowVersion,
  deleteCharter,
  deleteCharterEvalCase,
  deleteSecret,
  deleteTestCase,
  getAutonomousRunTrace,
  listAgentTools,
  listCharterEvalCases,
  listCharterRuns,
  listCharterVersions,
  listCharters,
  listEscalations,
  resumeAutonomousRun,
  runAllCharterEvalCases,
  runCharter,
  runCharterEvalCase,
  updateCharter,
  updateCharterEvalCase,
  getRunTrace,
  getWorkflowVersion,
  listSecrets,
  planAgent,
  listTestCases,
  listWorkflowRuns,
  listWorkflowTemplates,
  listWorkflowVersions,
  restoreWorkflowVersion,
  runTestCase,
  saveWorkflowGraph,
  suggestAnswerStructure,
  suggestNodeConfig,
  testRunWorkflow,
  updateWorkflow,
  validateWorkflowGraph,
} from "@/lib/actions/agentsStudio";
import type {
  AgentCharterEvalCaseInput,
  AgentCharterInput,
  AgentTestCaseInput,
  WorkflowGraphSaveInput,
  WorkflowNodeAnswerStructureSuggestionInput,
  WorkflowNodeConfigSuggestionInput,
  WorkflowStatus,
} from "@/types/agentsStudio";

async function unwrap<T>(result: ActionResult<T>): Promise<T> {
  if (!result.ok) throw new Error(result.error);
  return result.data;
}

export function useWorkflows(projectId: number) {
  return useQuery({
    queryKey: ["agent-workflows", projectId],
    queryFn: () => listWorkflows(projectId).then(unwrap),
  });
}

export function useCreateWorkflow(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: { name: string; description?: string }) => createWorkflow(projectId, input).then(unwrap),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["agent-workflows", projectId] }),
  });
}

export function useUpdateWorkflow(workflowId: number, projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: Partial<{ name: string; description: string; status: WorkflowStatus; is_template: boolean }>) =>
      updateWorkflow(workflowId, input).then(unwrap),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["agent-workflows", projectId] });
      // The Edit dialog is also where `is_template` is toggled, so
      // the template picker of the New dialog is stale until this is dropped.
      queryClient.invalidateQueries({ queryKey: ["agent-workflow-templates", projectId] });
    },
  });
}

// Autonomous agents N2 — the authority contract (AgentCharter). Charters and
// the tool menu are only fetched while the Charters manager is open.
export function useAgentTools(projectId: number, enabled: boolean) {
  return useQuery({
    queryKey: ["agent-tools", projectId],
    queryFn: () => listAgentTools(projectId).then(unwrap),
    enabled,
  });
}

export function useCharters(projectId: number, enabled: boolean) {
  return useQuery({
    queryKey: ["agent-charters", projectId],
    queryFn: () => listCharters(projectId).then(unwrap),
    enabled,
  });
}

export function useCharterVersions(projectId: number, charterId: number | null) {
  return useQuery({
    queryKey: ["agent-charter-versions", projectId, charterId],
    queryFn: () => listCharterVersions(projectId, charterId as number).then(unwrap),
    enabled: charterId !== null,
  });
}

export function useCreateCharter(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: AgentCharterInput) => createCharter(projectId, input).then(unwrap),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["agent-charters", projectId] }),
  });
}

export function useUpdateCharter(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ id, input }: { id: number; input: Partial<AgentCharterInput> }) =>
      updateCharter(projectId, id, input).then(unwrap),
    onSuccess: (_data, { id }) => {
      queryClient.invalidateQueries({ queryKey: ["agent-charters", projectId] });
      queryClient.invalidateQueries({ queryKey: ["agent-charter-versions", projectId, id] });
    },
  });
}

export function useDeleteCharter(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: number) => deleteCharter(projectId, id).then(unwrap),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["agent-charters", projectId] }),
  });
}

// Ops escalation inbox — paused autonomous runs awaiting a human.
export function useEscalations(projectId: number, enabled: boolean) {
  return useQuery({
    queryKey: ["agent-escalations", projectId],
    queryFn: () => listEscalations(projectId).then(unwrap),
    enabled,
  });
}

function invalidateAutonomous(queryClient: ReturnType<typeof useQueryClient>, projectId: number) {
  queryClient.invalidateQueries({ queryKey: ["agent-escalations", projectId] });
  queryClient.invalidateQueries({ queryKey: ["agent-charter-runs", projectId] });
}

export function useCancelAutonomousRun(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (runId: number) => cancelAutonomousRun(projectId, runId).then(unwrap),
    onSuccess: () => invalidateAutonomous(queryClient, projectId),
  });
}

export function useResumeAutonomousRun(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ runId, answer }: { runId: number; answer: string }) =>
      resumeAutonomousRun(projectId, runId, answer).then(unwrap),
    onSuccess: () => invalidateAutonomous(queryClient, projectId),
  });
}

// The live trace of one autonomous run — steps appear as the loop
// produces them; poll while the run is still running/paused.
export function useAutonomousRunTrace(projectId: number, runId: number | null) {
  return useQuery({
    queryKey: ["agent-run-trace", projectId, runId],
    queryFn: () => getAutonomousRunTrace(projectId, runId as number).then(unwrap),
    enabled: runId !== null,
    refetchInterval: (query) => {
      const s = query.state.data?.status;
      return s === "running" || s === "paused" ? 2000 : false;
    },
  });
}

export function useRunCharter(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: number) => runCharter(projectId, id).then(unwrap),
    onSuccess: (_data, id) => queryClient.invalidateQueries({ queryKey: ["agent-charter-runs", projectId, id] }),
  });
}

// An autonomous run makes several LLM/DB calls off-thread — poll while any run
// is still running so its result shows up without a manual refresh.
export function useCharterRuns(projectId: number, charterId: number | null) {
  return useQuery({
    queryKey: ["agent-charter-runs", projectId, charterId],
    queryFn: () => listCharterRuns(projectId, charterId as number).then(unwrap),
    enabled: charterId !== null,
    refetchInterval: (query) => {
      const runs = query.state.data?.runs ?? [];
      return runs.some((r) => r.status === "running") ? 2000 : false;
    },
  });
}

// The charter eval harness — a replayable suite per charter. Each
// case drives a real autonomous run off-thread, so poll while any case is
// running, exactly like the charter runs panel does.
export function useCharterEvalCases(projectId: number, charterId: number | null) {
  return useQuery({
    queryKey: ["agent-charter-eval-cases", projectId, charterId],
    queryFn: () => listCharterEvalCases(projectId, charterId as number).then(unwrap),
    enabled: charterId !== null,
    refetchInterval: (query) => ((query.state.data ?? []).some((c) => c.last_status === "running") ? 2000 : false),
  });
}

function invalidateEvalCases(
  queryClient: ReturnType<typeof useQueryClient>,
  projectId: number,
  charterId: number
) {
  queryClient.invalidateQueries({ queryKey: ["agent-charter-eval-cases", projectId, charterId] });
}

export function useCreateCharterEvalCase(projectId: number, charterId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: AgentCharterEvalCaseInput) => createCharterEvalCase(projectId, charterId, input).then(unwrap),
    onSuccess: () => invalidateEvalCases(queryClient, projectId, charterId),
  });
}

export function useUpdateCharterEvalCase(projectId: number, charterId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ caseId, input }: { caseId: number; input: AgentCharterEvalCaseInput }) =>
      updateCharterEvalCase(projectId, charterId, caseId, input).then(unwrap),
    onSuccess: () => invalidateEvalCases(queryClient, projectId, charterId),
  });
}

export function useDeleteCharterEvalCase(projectId: number, charterId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (caseId: number) => deleteCharterEvalCase(projectId, charterId, caseId).then(unwrap),
    onSuccess: () => invalidateEvalCases(queryClient, projectId, charterId),
  });
}

export function useRunCharterEvalCase(projectId: number, charterId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (caseId: number) => runCharterEvalCase(projectId, charterId, caseId).then(unwrap),
    onSuccess: () => invalidateEvalCases(queryClient, projectId, charterId),
  });
}

export function useRunAllCharterEvalCases(projectId: number, charterId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => runAllCharterEvalCases(projectId, charterId).then(unwrap),
    onSuccess: () => invalidateEvalCases(queryClient, projectId, charterId),
  });
}

// Plan an agent (autonomous agents N1) — an objective + datasource produce a
// proposed draft WorkflowDefinition. Invalidates the list so the new draft shows.
export function usePlanAgent(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: { objective: string; datasource_id: number; granted_tools?: string[] }) =>
      planAgent(projectId, input).then(unwrap),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["agent-workflows", projectId] }),
  });
}

// Project secret store — {{secrets.NAME}} values an
// HTTP Tool node references. Only fetched while the Secrets panel is open.
export function useSecrets(projectId: number, enabled: boolean) {
  return useQuery({
    queryKey: ["agent-secrets", projectId],
    queryFn: () => listSecrets(projectId).then(unwrap),
    enabled,
  });
}

export function useCreateSecret(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: { name: string; value: string }) => createSecret(projectId, input).then(unwrap),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["agent-secrets", projectId] }),
  });
}

export function useDeleteSecret(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: number) => deleteSecret(projectId, id).then(unwrap),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["agent-secrets", projectId] }),
  });
}

// Agent template library — templates available to a project (its
// own + platform LEGACY templates). Only fetched while the New dialog is open.
export function useWorkflowTemplates(projectId: number, enabled: boolean) {
  return useQuery({
    queryKey: ["agent-workflow-templates", projectId],
    queryFn: () => listWorkflowTemplates(projectId).then(unwrap),
    enabled,
  });
}

export function useCreateFromTemplate(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (templateId: number) => createFromTemplate(projectId, templateId).then(unwrap),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["agent-workflows", projectId] }),
  });
}

export function useDeleteWorkflow(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (workflowId: number) => deleteWorkflow(workflowId).then(unwrap),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["agent-workflows", projectId] }),
  });
}

export function useDuplicateWorkflow(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (workflowId: number) => duplicateWorkflow(workflowId).then(unwrap),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["agent-workflows", projectId] }),
  });
}

export function useWorkflowGraph(workflowId: number, options?: { enabled?: boolean }) {
  return useQuery({
    queryKey: ["agent-workflow-graph", workflowId],
    queryFn: () => getWorkflowGraph(workflowId).then(unwrap),
    enabled: options?.enabled ?? true,
  });
}

export function useSaveWorkflowGraph(workflowId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: WorkflowGraphSaveInput) => saveWorkflowGraph(workflowId, input).then(unwrap),
    onSuccess: (graph) => queryClient.setQueryData(["agent-workflow-graph", workflowId], graph),
  });
}

// Live graph validation — the Studio calls this (debounced) with
// the current in-progress graph; returns the warn-only structural problems.
// Never persists, never blocks a save — feeds the warnings panel.
export function useValidateWorkflowGraph(workflowId: number) {
  return useMutation({
    mutationFn: (input: WorkflowGraphSaveInput) => validateWorkflowGraph(workflowId, input).then(unwrap),
  });
}

// Studio Test Run — runs the saved graph on a sample input.
export function useTestRunWorkflow(workflowId: number) {
  return useMutation({
    mutationFn: (input: { input: string; datasource_id: number }) =>
      testRunWorkflow(workflowId, input).then(unwrap),
  });
}

// The trace of one run — fetched once the run finishes (runId known from the
// realtime socket). Disabled until a runId is available.
export function useRunTrace(workflowId: number, runId: number | null) {
  return useQuery({
    queryKey: ["agent-workflow-run-trace", workflowId, runId],
    queryFn: () => getRunTrace(workflowId, runId as number).then(unwrap),
    enabled: runId !== null,
  });
}

// Per-agent observability — recent runs + status summary + spend.
// Only fetched while the Runs panel is open.
export function useWorkflowRuns(workflowId: number, enabled: boolean) {
  return useQuery({
    queryKey: ["agent-workflow-runs", workflowId],
    queryFn: () => listWorkflowRuns(workflowId).then(unwrap),
    enabled,
  });
}

// Kill switch (Ops-console first slice) — cancel a paused run.
export function useCancelRun(workflowId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (runId: number) => cancelRun(workflowId, runId).then(unwrap),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["agent-workflow-runs", workflowId] }),
  });
}

// Versioning — saved snapshots of a workflow's graph. Only
// fetched while the Versions panel is open.
export function useWorkflowVersions(workflowId: number, enabled: boolean) {
  return useQuery({
    queryKey: ["agent-workflow-versions", workflowId],
    queryFn: () => listWorkflowVersions(workflowId).then(unwrap),
    enabled,
  });
}

export function useWorkflowVersion(workflowId: number, versionId: number | null) {
  return useQuery({
    queryKey: ["agent-workflow-version", workflowId, versionId],
    queryFn: () => getWorkflowVersion(workflowId, versionId as number).then(unwrap),
    enabled: versionId !== null,
  });
}

export function useCreateWorkflowVersion(workflowId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: { label?: string }) => createWorkflowVersion(workflowId, input).then(unwrap),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["agent-workflow-versions", workflowId] }),
  });
}

export function useRestoreWorkflowVersion(workflowId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (versionId: number) => restoreWorkflowVersion(workflowId, versionId).then(unwrap),
    onSuccess: (graph) => {
      // Restore replaced the live graph and auto-snapshotted the prior state —
      // refresh both the canvas and the versions list.
      queryClient.setQueryData(["agent-workflow-graph", workflowId], graph);
      queryClient.invalidateQueries({ queryKey: ["agent-workflow-versions", workflowId] });
    },
  });
}

// Evaluation cases. Polls while any case is still running so a
// dispatched verdict shows up without a manual refresh.
export function useTestCases(workflowId: number, enabled: boolean) {
  return useQuery({
    queryKey: ["agent-workflow-test-cases", workflowId],
    queryFn: () => listTestCases(workflowId).then(unwrap),
    enabled,
    refetchInterval: (query) =>
      (query.state.data ?? []).some((tc) => tc.last_status === "running") ? 2000 : false,
  });
}

export function useCreateTestCase(workflowId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: AgentTestCaseInput) => createTestCase(workflowId, input).then(unwrap),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["agent-workflow-test-cases", workflowId] }),
  });
}

export function useDeleteTestCase(workflowId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: number) => deleteTestCase(workflowId, id).then(unwrap),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["agent-workflow-test-cases", workflowId] }),
  });
}

export function useRunTestCase(workflowId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: number) => runTestCase(workflowId, id).then(unwrap),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["agent-workflow-test-cases", workflowId] }),
  });
}

// Single-shot, nothing cached — a fresh proposal each time the "chat with
// AI" popover's Generate button is clicked, never persisted server-side.
export function useSuggestNodeConfig(workflowId: number) {
  return useMutation({
    mutationFn: (input: WorkflowNodeConfigSuggestionInput) => suggestNodeConfig(workflowId, input).then(unwrap),
  });
}

// Get Answer's own "chat with AI", scoped to just Answer Expected Structure
// (separate from the generic Config (JSON) one above). Same single-shot, nothing-cached posture.
export function useSuggestAnswerStructure(workflowId: number) {
  return useMutation({
    mutationFn: (input: WorkflowNodeAnswerStructureSuggestionInput) =>
      suggestAnswerStructure(workflowId, input).then(unwrap),
  });
}
