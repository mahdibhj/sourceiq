// Agents Workspace — a chat screen where a
// project member picks an "Agent" (a WorkflowDefinition whose Prompt
// trigger's Type is Explore Data Source, see types/agentsStudio.ts's
// PromptTriggerType) and a Data Source, then chats. Get Answer/Execute Query
// nodes really execute, and the assistant reply itself is the workflow's
// real "final step" result when one exists (see AgentChatMessageStatus
// below). A
// workflow with no single unambiguous final step gets a fixed reply
// explaining that it has no final Get Answer step. File attachments are stored
// (apps/agents_workspace/models.py's AgentChatAttachment) but not read by
// anything yet.

import type { PreviewSample } from "./sqldev";

export type AgentListItem = {
  id: number;
  name: string;
  description: string;
};

export type AgentChatAttachment = {
  id: number;
  file: string;
  original_filename: string;
  uploaded_at: string;
};

export type AgentChatMessageRole = "user" | "assistant";

// "final" is every user message, and an assistant reply whose content is
// already settled (the old fixed placeholder, or a real workflow result
// that already landed). "pending_workflow_result" is an assistant reply created for a workflow whose "final
// step" — its single, unambiguous top-level Get Answer node with no
// outgoing edges — is still being resolved by the Celery task dispatched
// alongside this message; `content` is blank while this holds, and the chat
// screen shows a "thinking" indicator in its place instead of rendering it
// (see agent-chat-screen.tsx's MessageBubble) until useChatSession's
// polling (hooks/useAgentsWorkspace.ts) picks up the real content and this
// flips to "final".
// "pending_user_input" — an assistant reply whose
// run PAUSED at an ask_user node's interrupt(), waiting on the chat user; the
// question + choices ride in `pending_interrupt`, the chat renders an answer
// control, and posting the answer (POST .../answer/) resumes the run.
export type AgentChatMessageStatus = "final" | "pending_workflow_result" | "pending_user_input";

// The question a paused run is asking the chat user (ask_user's own interrupt()
// payload) — only present while status is "pending_user_input".
export type AgentChatPendingInterrupt = {
  node_label: string;
  question: string;
  answer_mode: "free_text" | "single_choice" | "multi_choice";
  choices: string[];
  run_id: number;
};

export type AgentChatMessage = {
  id: number;
  role: AgentChatMessageRole;
  content: string;
  status: AgentChatMessageStatus;
  // A short, human-readable label of whatever get_answer_runner.py is
  // currently doing for this reply — e.g.
  // `Running "Extract Line Items"…` — only ever meaningful while `status`
  // is "pending_workflow_result"; blank otherwise.
  current_step: string;
  pending_interrupt: AgentChatPendingInterrupt | null;
  created_at: string;
  attachments: AgentChatAttachment[];
};

export type AgentChatSessionListItem = {
  id: number;
  workflow: number;
  workflow_name: string;
  datasource: number;
  datasource_name: string;
  created_at: string;
  updated_at: string;
};

export type AgentChatSessionDetail = AgentChatSessionListItem & {
  messages: AgentChatMessage[];
};

export type SendChatMessageResult = {
  user_message: AgentChatMessage;
  assistant_message: AgentChatMessage;
};

// A Get Answer node's cached execution result for one message. Computed automatically when the
// message was sent (backend `get_answer_runner.py`); this is a read of
// whatever was cached then, never a fresh trigger. `answer` is null when
// `error` is set (e.g. no active LLM provider configured for the project).
// `loop_index` is null for a node that isn't nested inside a ForEach (runs
// once per message, unchanged); a node nested inside a ForEach with resolved
// Loop Items runs
// once per real loop item instead, each with its own non-null loop_index —
// which specific iteration this result is for depends on which `?loop_index=`
// query param the request passed (getGetAnswerResult).
export type GetAnswerResult = {
  prompt: string;
  answer: Record<string, unknown> | null;
  error: string;
  loop_index: number | null;
};

// An Execute Query node's cached execution result for one message
// (real, non-preview execution). Same posture as GetAnswerResult above: computed automatically
// when the message was sent, a read of whatever was cached then, never a
// fresh trigger. `result` reuses sqldev's own PreviewSample shape verbatim —
// it's the exact same `apps.datasources.connectors.run_read_only_query`
// return value SQL Dev's own query preview already produces. `result` is
// null when `error` is set (bad/disallowed SQL, or a real driver error).
// Same `loop_index`/`?loop_index=` semantics as GetAnswerResult.
export type ExecuteQueryResult = {
  query: string;
  result: PreviewSample | null;
  error: string;
  loop_index: number | null;
};
