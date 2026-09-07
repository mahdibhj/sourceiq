"use server";

import { revalidatePath } from "next/cache";
import { ApiError, apiFetch } from "@/lib/api/client";
import type {
  AgentChatSessionDetail,
  AgentChatSessionListItem,
  AgentListItem,
  ExecuteQueryResult,
  GetAnswerResult,
  SendChatMessageResult,
} from "@/types/agentsWorkspace";

export type ActionResult<T> = { ok: true; data: T } | { ok: false; error: string };

function toError(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

export async function listAgents(projectId: number): Promise<ActionResult<AgentListItem[]>> {
  try {
    const agents = await apiFetch<AgentListItem[]>(`/api/v1/projects/${projectId}/agents-workspace/agents/`);
    return { ok: true, data: agents };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load agents.") };
  }
}

export async function listChatSessions(projectId: number): Promise<ActionResult<AgentChatSessionListItem[]>> {
  try {
    const sessions = await apiFetch<AgentChatSessionListItem[]>(
      `/api/v1/projects/${projectId}/agents-workspace/sessions/`
    );
    return { ok: true, data: sessions };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load chats.") };
  }
}

export async function createChatSession(
  projectId: number,
  input: { workflow: number; datasource: number }
): Promise<ActionResult<AgentChatSessionDetail>> {
  try {
    const session = await apiFetch<AgentChatSessionDetail>(
      `/api/v1/projects/${projectId}/agents-workspace/sessions/`,
      { method: "POST", body: JSON.stringify(input) }
    );
    revalidatePath("/orgs", "layout");
    return { ok: true, data: session };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to start chat — pick an Agent and a Data Source.") };
  }
}

export async function getChatSession(sessionId: number): Promise<ActionResult<AgentChatSessionDetail>> {
  try {
    const session = await apiFetch<AgentChatSessionDetail>(`/api/v1/agents-workspace/sessions/${sessionId}/`);
    return { ok: true, data: session };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load chat.") };
  }
}

export async function deleteChatSession(sessionId: number): Promise<ActionResult<null>> {
  try {
    await apiFetch<null>(`/api/v1/agents-workspace/sessions/${sessionId}/`, { method: "DELETE" });
    revalidatePath("/orgs", "layout");
    return { ok: true, data: null };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to delete chat.") };
  }
}

export async function sendChatMessage(
  sessionId: number,
  input: { content: string; files: File[] }
): Promise<ActionResult<SendChatMessageResult>> {
  try {
    const formData = new FormData();
    formData.set("content", input.content);
    for (const file of input.files) {
      formData.append("files", file);
    }
    const result = await apiFetch<SendChatMessageResult>(
      `/api/v1/agents-workspace/sessions/${sessionId}/messages/`,
      { method: "POST", body: formData }
    );
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to send message.") };
  }
}

// Answers a paused run's ask_user question —
// resumes the run with the chat user's answer. A server action so the Bearer
// token (httpOnly cookie) is attached server-side, exactly like every other
// call here — no client-readable token, no WebSocket needed for the answer.
export async function answerChatQuestion(
  sessionId: number,
  runId: number,
  answer: string | string[]
): Promise<ActionResult<null>> {
  try {
    await apiFetch<null>(`/api/v1/agents-workspace/sessions/${sessionId}/answer/`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ run_id: runId, answer }),
    });
    return { ok: true, data: null };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to send your answer.") };
  }
}

export async function getGetAnswerResult(
  sessionId: number,
  messageId: number,
  nodeId: number,
  // Which loop iteration's cached result to fetch (real per-iteration Get
  // Answer execution) for a node nested inside a ForEach; omitted means "the
  // non-looped result".
  loopIndex?: number
): Promise<ActionResult<GetAnswerResult>> {
  try {
    const query = loopIndex !== undefined ? `?loop_index=${loopIndex}` : "";
    const result = await apiFetch<GetAnswerResult>(
      `/api/v1/agents-workspace/sessions/${sessionId}/messages/${messageId}/get-answer/${nodeId}/${query}`
    );
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "This Get Answer node hasn't run for this message.") };
  }
}

export async function getExecuteQueryResult(
  sessionId: number,
  messageId: number,
  nodeId: number,
  // Same meaning as getGetAnswerResult's own loopIndex param.
  loopIndex?: number
): Promise<ActionResult<ExecuteQueryResult>> {
  try {
    const query = loopIndex !== undefined ? `?loop_index=${loopIndex}` : "";
    const result = await apiFetch<ExecuteQueryResult>(
      `/api/v1/agents-workspace/sessions/${sessionId}/messages/${messageId}/execute-query/${nodeId}/${query}`
    );
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "This Execute Query node hasn't run for this message.") };
  }
}
