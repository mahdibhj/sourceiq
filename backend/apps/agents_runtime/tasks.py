"""Celery tasks for agents_runtime.

An autonomous run makes several LLM/DB calls, so it runs off the request thread
on the same Celery queue as the rest of the engine — the endpoint creates the
run (returning its id at once) and dispatches this to drive the loop.
"""

from celery import shared_task


@shared_task
def drive_autonomous_run_task(run_id, user_id=None):
    from django.contrib.auth import get_user_model

    from .models import WorkflowRun
    from .reasoning import drive_autonomous_run

    run = WorkflowRun.objects.select_related("charter_version__charter__project").filter(pk=run_id).first()
    # Idempotent guard: only a still-running autonomous run is driven — a
    # double-dispatch or an already-finished run is a no-op.
    if run is None or run.kind != WorkflowRun.Kind.AUTONOMOUS or run.status != WorkflowRun.Status.RUNNING:
        return
    user = get_user_model().objects.filter(pk=user_id).first() if user_id else None
    drive_autonomous_run(run, triggered_by=user)
