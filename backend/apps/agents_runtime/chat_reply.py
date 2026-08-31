"""Bridges this engine's own `run_workflow` to the chat's *real* reply —
without this, a run would complete and the chat would still show nothing
back, since nothing in the compiled graph touches `AgentChatMessage`'s own
`content`/`status` at all.

Reuses the shared `find_final_get_answer_node`/`_finalize_chat_reply`/
`_report_step` helpers from `agents_workspace.chat_replies` — engine-agnostic
functions (they operate on plain `WorkflowNode`/`WorkflowEdge`/
`AgentChatMessageGetAnswer` rows, with zero engine-specific state). This engine's own `get_answer_node` (`actions.py`) writes to the very
same `AgentChatMessageGetAnswer` model those helpers read.
"""

from apps.agents_studio.models import WorkflowEdge, WorkflowNode
from apps.agents_workspace.chat_replies import _finalize_chat_reply, _report_step, find_final_get_answer_node
from apps.agents_workspace.models import AgentChatMessage

from .compiler import run_workflow
from .models import WorkflowRun


def run_workflow_for_message(session, message, assistant_message=None):
    """This engine's chat entry point — compiles+runs the session's current
    workflow graph (`compiler.run_workflow`, with live per-node `current_step`
    narration already threaded through it), then finalizes the chat's real
    reply. `assistant_message` is `None`-safe throughout — a no-op finalize,
    matching direct test calls that have no chat dispatch."""
    workflow = session.workflow
    nodes = list(WorkflowNode.objects.filter(workflow=workflow))
    nodes_by_id = {n.id: n for n in nodes}
    edges = list(WorkflowEdge.objects.filter(workflow=workflow))
    get_answer_nodes = [n for n in nodes if n.node_type == WorkflowNode.NodeType.GET_ANSWER]
    final_node = find_final_get_answer_node(get_answer_nodes, edges, nodes_by_id)

    stream_final_id = _stream_final_node_id(final_node)
    try:
        run, final_state = run_workflow(
            workflow, session, message.id, assistant_message=assistant_message, stream_final_node_id=stream_final_id
        )
    except Exception as exc:
        _finalize_failed_reply(assistant_message, exc)
        raise
    return _finalize_or_leave_paused(
        run, message, assistant_message, final_node, final_state, streamed_final=stream_final_id is not None
    )


def resume_workflow_for_message(run, resume_payload):
    """Continues a `paused` run once a reviewer has answered
    its `project_intervention`, then finalizes the chat reply if the run
    completed — the resume-side counterpart of `run_workflow_for_message`.
    Finds the run's own triggering message and its pending assistant reply
    (the one still `PENDING_WORKFLOW_RESULT` in the session) rather than
    re-deriving them: a run knows its `message` (FK), and a paused run leaves
    exactly one pending reply."""
    from .compiler import resume_workflow

    message = run.message
    assistant_message = None
    if message is not None:
        # The paused reply is the one either awaiting the user's input (an
        # ask_user) or still marked pending (a project_intervention).
        assistant_message = (
            AgentChatMessage.objects.filter(
                session=run.session, role=AgentChatMessage.Role.ASSISTANT,
                status__in=[
                    AgentChatMessage.Status.PENDING_USER_INPUT,
                    AgentChatMessage.Status.PENDING_WORKFLOW_RESULT,
                ],
            )
            .order_by("id")
            .last()
        )
        # Clear the question and flip back to "thinking" while the run resumes.
        if assistant_message is not None and assistant_message.status == AgentChatMessage.Status.PENDING_USER_INPUT:
            assistant_message.status = AgentChatMessage.Status.PENDING_WORKFLOW_RESULT
            assistant_message.pending_interrupt = None
            assistant_message.save(update_fields=["status", "pending_interrupt"])
    workflow = run.workflow
    nodes = list(WorkflowNode.objects.filter(workflow=workflow))
    edges = list(WorkflowEdge.objects.filter(workflow=workflow))
    get_answer_nodes = [n for n in nodes if n.node_type == WorkflowNode.NodeType.GET_ANSWER]
    final_node = find_final_get_answer_node(get_answer_nodes, edges, {n.id: n for n in nodes})

    stream_final_id = _stream_final_node_id(final_node)
    try:
        run, final_state = resume_workflow(
            run, resume_payload, assistant_message=assistant_message, stream_final_node_id=stream_final_id
        )
    except Exception as exc:
        _finalize_failed_reply(assistant_message, exc)
        raise
    return _finalize_or_leave_paused(
        run, message, assistant_message, final_node, final_state, streamed_final=stream_final_id is not None
    )


def _finalize_failed_reply(assistant_message, exc):
    """A run that raised — a compile error (an unsupported graph shape) or a
    node that failed — never produced a reply. Surface the failure in the chat
    instead of leaving the bubble stuck 'thinking' forever (the run is already
    marked FAILED in `_drive`; this just makes the chat reflect it). Best-effort
    and None-safe; the exception is still re-raised by the caller so Celery logs
    the real failure."""
    if assistant_message is None:
        return
    assistant_message.content = f"This agent couldn't complete its run: {exc}"
    assistant_message.status = AgentChatMessage.Status.FINAL
    assistant_message.current_step = ""
    assistant_message.save(update_fields=["content", "status", "current_step"])


def _stream_final_node_id(final_node):
    """The final Get Answer node's id when it's flagged
    `config.stream`, else None. Only that node streams — a non-final flagged node
    would stream text nobody sees and would break its own downstream
    references, so streaming is deliberately confined to the reply node."""
    if final_node is None:
        return None
    return final_node.id if (final_node.config or {}).get("stream") else None


def _finalize_or_leave_paused(run, message, assistant_message, final_node, final_state, streamed_final=False):
    # A paused run (an interrupt()) hasn't produced its final
    # answer yet — surface what it's asking on the assistant reply so the chat
    # can render an answer control, and leave it pending; posting the
    # answer resumes the run. A None message (direct/test caller) simply skips
    # finalization, same as `_finalize_chat_reply`'s own None-safety.
    if run.status == WorkflowRun.Status.PAUSED:
        if assistant_message is not None:
            interrupts = final_state.get("__interrupt__") if isinstance(final_state, dict) else None
            payload = interrupts[0].value if interrupts else {}
            assistant_message.status = AgentChatMessage.Status.PENDING_USER_INPUT
            assistant_message.pending_interrupt = {**payload, "run_id": run.id}
            assistant_message.current_step = ""
            assistant_message.save(update_fields=["status", "pending_interrupt", "current_step"])
        return run, final_state
    if message is not None:
        if streamed_final:
            # The streaming final executor already wrote the reply as
            # it streamed and marked it FINAL — don't run _finalize_chat_reply,
            # which would overwrite that human-readable text with the node's
            # JSON. The one gap: a flagged final node that never ran (unreachable
            # in the executed path) leaves the reply pending — give it the same
            # graceful fallback _finalize_chat_reply would.
            if assistant_message is not None:
                assistant_message.refresh_from_db()
                if assistant_message.status != AgentChatMessage.Status.FINAL:
                    assistant_message.content = "The workflow's final step didn't produce anything to reply with."
                    assistant_message.status = AgentChatMessage.Status.FINAL
                    assistant_message.save(update_fields=["content", "status"])
            return run, final_state
        if final_node is not None:
            _report_step(assistant_message, "Preparing the final answer…")
        _finalize_chat_reply(message, assistant_message, final_node)
    return run, final_state
