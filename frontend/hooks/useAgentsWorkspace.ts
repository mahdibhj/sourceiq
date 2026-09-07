import { useMutation, useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  type ActionResult,
  answerChatQuestion,
  createChatSession,
  deleteChatSession,
  getChatSession,
  getExecuteQueryResult,
  getGetAnswerResult,
  listAgents,
  listChatSessions,
  sendChatMessage,
} from "@/lib/actions/agentsWorkspace";
import type { AgentChatSessionDetail, ExecuteQueryResult, GetAnswerResult } from "@/types/agentsWorkspace";

async function unwrap<T>(result: ActionResult<T>): Promise<T> {
  if (!result.ok) throw new Error(result.error);
  return result.data;
}

export function useAgents(projectId: number) {
  return useQuery({
    queryKey: ["agent-workspace-agents", projectId],
    queryFn: () => listAgents(projectId).then(unwrap),
  });
}

export function useChatSessions(projectId: number) {
  return useQuery({
    queryKey: ["agent-chat-sessions", projectId],
    queryFn: () => listChatSessions(projectId).then(unwrap),
  });
}

export function useCreateChatSession(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: { workflow: number; datasource: number }) => createChatSession(projectId, input).then(unwrap),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["agent-chat-sessions", projectId] }),
  });
}

// Polls while the workflow's real "final step" result is still being
// resolved — an assistant message stays
// `status: "pending_workflow_result"` (blank content, agent-chat-screen.tsx
// shows a "thinking" indicator in its place) until the Celery task
// dispatched alongside its user message finishes and flips it to "final"
// with the real content. No fixed timeout/attempt cap, unlike this file's
// other polling hooks — real workflow execution is documented to sometimes
// take a couple of minutes (AGENT_BUILDER.md's Thirteenth step), so polling
// simply continues for as long as any message is genuinely still pending.
// `socketConnected` — when the real-time WebSocket is live it
// pushes an invalidation the instant anything changes (useSessionSocket), so
// the time-based poll is pure fallback: it runs only while the socket is DOWN
// (direct :3000 access, or a dropped connection). Callers that don't use the
// socket omit it (defaults false) and keep the original always-poll behavior.
export function useChatSession(sessionId: number, socketConnected = false) {
  return useQuery({
    queryKey: ["agent-chat-session", sessionId],
    queryFn: () => getChatSession(sessionId).then(unwrap),
    // Poll while a reply is still being resolved OR is waiting on the user (an
    // ask_user pause — so the reply updates after they answer and the
    // run resumes) — but only when the push channel isn't carrying that for us.
    refetchInterval: (query) => {
      if (socketConnected) return false;
      const pending = query.state.data?.messages.some(
        (m) => m.status === "pending_workflow_result" || m.status === "pending_user_input"
      );
      return pending ? 3000 : false;
    },
  });
}

// Answers a paused ask_user question, then refetches the
// session so the reply flips from "waiting on you" back to "thinking".
export function useAnswerChatQuestion(sessionId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: { runId: number; answer: string | string[] }) =>
      answerChatQuestion(sessionId, input.runId, input.answer).then(unwrap),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["agent-chat-session", sessionId] }),
  });
}

export function useDeleteChatSession(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (sessionId: number) => deleteChatSession(sessionId).then(unwrap),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["agent-chat-sessions", projectId] }),
  });
}

// Fetches several Get Answer nodes' cached results for the same message at
// once — used by the execution view to evaluate If-node conditions (an If's
// success_condition is checked against its Get Answer child's real answer,
// not a stored snapshot). `useQueries` (not several `useQuery` calls) so the
// node id list can vary in length across renders — e.g. before the graph has
// loaded — without breaking the rules of hooks. A node that never ran for
// this message 404s; `retry: false` since that's an expected, permanent
// outcome (an untaken branch), not a transient failure worth retrying.
export function useGetAnswerResults(sessionId: number, messageId: number, nodeIds: number[]) {
  return useQueries({
    queries: nodeIds.map((nodeId) => ({
      queryKey: ["get-answer-result", sessionId, messageId, nodeId],
      queryFn: (): Promise<GetAnswerResult> => getGetAnswerResult(sessionId, messageId, nodeId).then(unwrap),
      retry: false,
    })),
  });
}

// Fetches several Execute Query nodes' cached (non-looped) results for the
// same message at once — the Execute Query
// counterpart to useGetAnswerResults above, used by the execution view to
// tell which top-level nodes actually produced a real result for this
// message (data-flow edge coloring). Same query keys as
// useExecuteQueryResult's own default (loopIndex omitted), so results are
// shared via React Query's cache rather than re-fetched. A node that never
// ran for this message 404s; `retry: false` since that's an expected,
// permanent outcome, not a transient failure worth retrying.
export function useExecuteQueryResults(sessionId: number, messageId: number, nodeIds: number[]) {
  return useQueries({
    queries: nodeIds.map((nodeId) => ({
      queryKey: ["execute-query-result", sessionId, messageId, nodeId, undefined],
      queryFn: (): Promise<ExecuteQueryResult> => getExecuteQueryResult(sessionId, messageId, nodeId).then(unwrap),
      retry: false,
    })),
  });
}

// Live-fetches one Execute Query node's cached query+result for one
// specific iteration (for an inline "SQL Query" field in the Executor's own
// node panel, not just a "See all data" link out to see what ran). `nodeId` undefined disables the query entirely
// (e.g. a nested node whose ForEach hasn't resolved a real iteration yet —
// nothing well-defined to fetch).
//
// Execution is dispatched to Celery (Thirteenth step, AGENT_BUILDER.md),
// not run synchronously in-request, so a real "hasn't run *yet*" (still
// queued/running) and a real "never going to run" (e.g. unresolved Query
// Content) look identical from here — both 404 — until enough time has
// passed. `refetchInterval` polls every 2.5s while still erroring, giving a
// real in-flight run a real chance to land instead of the panel looking
// permanently broken the instant it's opened; stops after 6 failed attempts
// (~15s) rather than polling forever once a node genuinely never ran.
export function useExecuteQueryResult(sessionId: number, messageId: number, nodeId: number | undefined, loopIndex: number | undefined) {
  return useQuery({
    queryKey: ["execute-query-result", sessionId, messageId, nodeId, loopIndex],
    queryFn: (): Promise<ExecuteQueryResult> => getExecuteQueryResult(sessionId, messageId, nodeId as number, loopIndex).then(unwrap),
    enabled: nodeId !== undefined,
    retry: false,
    refetchInterval: (query) => (query.state.status === "error" && query.state.fetchFailureCount < 6 ? 2500 : false),
    refetchIntervalInBackground: false,
  });
}

// Fetches Get Answer results at *several specific* (node, iteration) pairs
// at once (for Incremental Variables' Executor preview, which needs *every* real iteration's own answer, not just one
// node's non-looped result the way useGetAnswerResults above fetches, or
// one specific iteration the way an inline field elsewhere fetches).
// Takes an explicit list of requests rather than a single nodeId + several
// iterations, since multiple Increment Value steps can each reference a
// *different* Get Answer node — so it also covers "several different nodes, each at several iterations" without
// calling this hook more than once (hooks can't be called a variable
// number of times). Same query keys as useGetAnswerResults/a hypothetical
// singular per-iteration fetch, so results are shared via React Query's own
// cache rather than re-fetched. Same async-dispatch polling posture as
// useExecuteQueryResult — a run genuinely still in flight and a node that
// will never run both 404 identically at first.
export function useGetAnswerResultsAtIterations(sessionId: number, messageId: number, requests: { nodeId: number; loopIndex: number }[]) {
  return useQueries({
    queries: requests.map(({ nodeId, loopIndex }) => ({
      queryKey: ["get-answer-result", sessionId, messageId, nodeId, loopIndex],
      queryFn: (): Promise<GetAnswerResult> => getGetAnswerResult(sessionId, messageId, nodeId, loopIndex).then(unwrap),
      retry: false,
      refetchInterval: (query: { state: { status: string; fetchFailureCount: number } }) =>
        query.state.status === "error" && query.state.fetchFailureCount < 6 ? 2500 : false,
      refetchIntervalInBackground: false,
    })),
  });
}

// Same idea as useGetAnswerResultsAtIterations above, for Execute Query
// results — Incremental Variables' Execute Query source.
export function useExecuteQueryResultsAtIterations(sessionId: number, messageId: number, requests: { nodeId: number; loopIndex: number }[]) {
  return useQueries({
    queries: requests.map(({ nodeId, loopIndex }) => ({
      queryKey: ["execute-query-result", sessionId, messageId, nodeId, loopIndex],
      queryFn: (): Promise<ExecuteQueryResult> => getExecuteQueryResult(sessionId, messageId, nodeId, loopIndex).then(unwrap),
      retry: false,
      refetchInterval: (query: { state: { status: string; fetchFailureCount: number } }) =>
        query.state.status === "error" && query.state.fetchFailureCount < 6 ? 2500 : false,
      refetchIntervalInBackground: false,
    })),
  });
}

export function useSendChatMessage(sessionId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: { content: string; files: File[] }) => sendChatMessage(sessionId, input).then(unwrap),
    onSuccess: (result) => {
      queryClient.setQueryData(
        ["agent-chat-session", sessionId],
        (current: AgentChatSessionDetail | undefined) =>
          current && {
            ...current,
            messages: [...current.messages, result.user_message, result.assistant_message],
          }
      );
    },
  });
}
