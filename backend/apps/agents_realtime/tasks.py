"""Celery tasks for the real-time layer.

Resuming a paused run is real work — it recompiles and re-invokes the graph
from its checkpoint — so it runs on the same Celery `llm` queue the initial
run does, not inline in the WebSocket consumer (which must stay responsive).
The consumer only validates + dispatches; this task does the heavy lifting.
"""

from celery import shared_task


@shared_task
def resume_workflow_task(run_id, resume_payload):
    from apps.agents_runtime.chat_reply import resume_workflow_for_message
    from apps.agents_runtime.models import WorkflowRun

    run = WorkflowRun.objects.select_related("workflow", "session", "message").filter(pk=run_id).first()
    # Idempotent guard: only a genuinely paused run resumes — a double-send,
    # or a run already cancelled/abandoned/completed, is a no-op rather than
    # a re-invocation.
    if run is None or run.status != WorkflowRun.Status.PAUSED:
        return
    resume_workflow_for_message(run, resume_payload)
