"""Celery wrapper for the agent chat runner. Dispatched by
`AgentChatMessageView.post` onto the existing Celery `llm` queue rather than
run synchronously in-request: a real workflow's fan-out can make
several sequential LLM calls per message, which can exceed gunicorn's 120s
worker timeout and kill the whole request. Decoupling it means message-send returns
immediately once the user message and the stub assistant reply are persisted,
and the real result fills in whenever the run finishes — the Executor already
treats "hasn't run yet" as a graceful state, not a crash.

Every session runs the LangGraph engine
(`agents_runtime.chat_reply.run_workflow_for_message`); there is no
per-session engine dispatch."""

from celery import shared_task

from .models import AgentChatMessage, AgentChatSession


@shared_task
def run_get_answers_for_message_task(session_id, message_id, assistant_message_id=None):
    session = AgentChatSession.objects.select_related("project", "workflow", "datasource").get(pk=session_id)
    message = AgentChatMessage.objects.get(pk=message_id)
    # `assistant_message_id` — the stub assistant reply `AgentChatMessageView.post`
    # created, whose real content the run fills in once it finishes; None-safe
    # for any direct caller that doesn't pass one.
    assistant_message = AgentChatMessage.objects.get(pk=assistant_message_id) if assistant_message_id else None

    from apps.agents_runtime.chat_reply import run_workflow_for_message

    run_workflow_for_message(session, message, assistant_message=assistant_message)
