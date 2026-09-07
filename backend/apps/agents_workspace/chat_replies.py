"""Shared chat-reply helpers for the agent engine.

These functions are engine-agnostic: they operate on plain
`WorkflowNode`/`WorkflowEdge` graph shape and on `AgentChatMessage`/
`AgentChatMessageGetAnswer` rows, with no runner-specific state, and are used
by the LangGraph engine (`agents_runtime.chat_reply`/`compiler`).
"""

import json

from apps.agents_studio.models import WorkflowNode

from .models import AgentChatMessage, AgentChatMessageGetAnswer


def _enclosing_for_each(node, nodes_by_id):
    """Mirrors findEnclosingForEach (workflow-canvas.tsx): walks up
    `parent_node` through any number of GROUP containers — a plain Group has
    zero execution meaning of its own — stopping at the first FOR_EACH found,
    or returning None the instant anything else (a top-level node, or a
    non-Group/non-ForEach container) is hit."""
    current = nodes_by_id.get(node.parent_node_id) if node.parent_node_id else None
    while current is not None:
        if current.node_type == WorkflowNode.NodeType.FOR_EACH:
            return current
        if current.node_type != WorkflowNode.NodeType.GROUP:
            return None
        current = nodes_by_id.get(current.parent_node_id) if current.parent_node_id else None
    return None


def find_final_get_answer_node(get_answer_nodes, edges, nodes_by_id):
    """The workflow's single unambiguous "final step" — a top-level Get Answer node (not nested inside any
    ForEach — a looped node produces several per-iteration answers, not one
    singular final answer) with no outgoing edges at all, i.e. nothing else
    in the graph is wired to run after it. Returns None — no special chat-
    reply behavior — unless exactly one such node exists; zero or several
    candidates (e.g. two branches of an If each ending in their own Get
    Answer) is an ambiguous shape this deliberately doesn't guess at, same
    graceful-degradation posture as everything else here. Public (used by the
    LangGraph engine's own `chat_reply`/`compiler` and
    `views.AgentChatMessageView.post`, which needs to know up front whether to
    mark a fresh assistant reply pending)."""
    candidates = [
        n
        for n in get_answer_nodes
        if _enclosing_for_each(n, nodes_by_id) is None and not any(e.source_node_id == n.id for e in edges)
    ]
    return candidates[0] if len(candidates) == 1 else None


def _finalize_chat_reply(message, assistant_message, final_node):
    """Replaces the assistant reply's content with the workflow's real final
    result — `final_node`'s own configured Response
    Value key if set (the same single human-readable scalar Query Content's own
    Response Value source already reads), else the whole cached answer as pretty
    JSON. A `final_node` that errored (e.g. no active LLM provider) or never ran
    (empty prompt) still gets a real, graceful reply — never left on the old
    placeholder text with no indication anything happened. `assistant_message`
    is None for a direct caller that didn't get one — a no-op then, same as
    `final_node` being None (no single final step)."""
    if assistant_message is None:
        return
    if final_node is None:
        assistant_message.status = AgentChatMessage.Status.FINAL
        assistant_message.save(update_fields=["status"])
        return
    result = AgentChatMessageGetAnswer.objects.filter(message=message, node_id=final_node.id, loop_index=None).first()
    if result is None:
        content = "The workflow's final step didn't produce anything to reply with."
    elif result.error:
        content = f"The workflow's final step couldn't produce an answer: {result.error}"
    else:
        response_value = (final_node.config or {}).get("response_value") or {}
        key = response_value.get("key")
        if key and isinstance(result.answer, dict) and key in result.answer:
            value = result.answer[key]
            content = value if isinstance(value, str) else json.dumps(value)
        else:
            content = json.dumps(result.answer, indent=2)
    assistant_message.content = content
    assistant_message.status = AgentChatMessage.Status.FINAL
    assistant_message.save(update_fields=["content", "status"])


def _report_step(assistant_message, label):
    """Updates the assistant reply's own `current_step` in place — a short,
    human-readable narration of whatever this run is doing right now
    (so the chat's "thinking" state isn't silent for the whole run, which can
    genuinely take 30-90+ real seconds). A plain
    `.update()`, not `.save()` — cheap, atomic, and never touches
    `content`/`status` — safe to call many times over one run. A no-op with no
    `assistant_message` at all (direct/test callers that don't pass one)."""
    if assistant_message is None:
        return
    AgentChatMessage.objects.filter(pk=assistant_message.id).update(current_step=label)
