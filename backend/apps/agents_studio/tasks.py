"""Agent evaluation runners.

Two harnesses, deliberately the same shape:

- `run_agent_test_case_task` — one saved `AgentTestCase` through the *same*
  LangGraph engine path as a real chat (`chat_reply.run_workflow_for_message`),
  on a dedicated test session.
- `run_charter_eval_case_task` — one saved `AgentCharterEvalCase` through the
  *same* reasoning loop as a real autonomous run (`reasoning.drive_autonomous_run`),
  under the charter's own contract (AUTONOMOUS_AGENT.md phase 4, N2 Phase G).

Both then evaluate their assertion against the agent's final output with the one
operator language (`evaluate_success_condition_operator`) and record the verdict
on the case. Dispatched to Celery so a slow (real-LLM) run never blocks the
request — the Studio polls the case for its updated status.
"""

from celery import shared_task
from django.utils import timezone


@shared_task
def run_agent_test_case_task(test_case_id):
    from apps.agents_runtime.chat_reply import run_workflow_for_message
    from apps.agents_runtime.compiler import evaluate_success_condition_operator
    from apps.agents_runtime.models import WorkflowRun
    from apps.agents_workspace.models import AgentChatMessage, AgentChatSession

    from .models import AgentTestCase

    tc = AgentTestCase.objects.select_related("workflow__project", "datasource").get(pk=test_case_id)
    tc.last_status = AgentTestCase.Status.RUNNING
    tc.save(update_fields=["last_status"])

    # A dedicated, reusable test session for test-case runs (created_by=None
    # distinguishes these from a user's own interactive Test Run session).
    session, _created = AgentChatSession.objects.get_or_create(
        workflow=tc.workflow, datasource=tc.datasource, is_test=True, created_by=None,
        defaults={"project": tc.workflow.project},
    )
    message = AgentChatMessage.objects.create(session=session, role=AgentChatMessage.Role.USER, content=tc.input)
    assistant = AgentChatMessage.objects.create(
        session=session, role=AgentChatMessage.Role.ASSISTANT, content="",
        status=AgentChatMessage.Status.PENDING_WORKFLOW_RESULT,
    )

    status = AgentTestCase.Status.ERROR
    actual = ""
    try:
        run, _final_state = run_workflow_for_message(session, message, assistant_message=assistant)
        if run.status == WorkflowRun.Status.PAUSED:
            actual = "This agent paused waiting for user input — test cases can't answer interactively yet."
        else:
            assistant.refresh_from_db()
            actual = assistant.content or ""
            passed = evaluate_success_condition_operator(tc.assert_operator, actual, tc.assert_value)
            status = AgentTestCase.Status.PASSED if passed else AgentTestCase.Status.FAILED
    except Exception as exc:  # noqa: BLE001 — the verdict captures any failure verbatim
        actual = f"The agent run errored: {exc}"

    tc.last_status = status
    tc.last_actual = actual
    tc.last_run_at = timezone.now()
    tc.save(update_fields=["last_status", "last_actual", "last_run_at"])


@shared_task
def run_charter_eval_case_task(case_id, user_id=None):
    """Replay one charter eval case (N2 Phase G): drive the real reasoning loop
    under this charter's contract, then assert on the run's final answer.

    The loop is driven **synchronously here** rather than dispatched to
    `drive_autonomous_run_task`: this task already runs off the request thread,
    and the verdict can only be recorded once the run has actually terminated.
    An eval run is a real run — it burns the charter's budgets, is visible in the
    Ops views, and counts toward the period spend, deliberately: an evaluation
    that ran under laxer rules than production would measure the wrong system.
    """
    from django.contrib.auth import get_user_model

    from apps.agents_runtime.compiler import evaluate_success_condition_operator
    from apps.agents_runtime.costs import charter_period_spend, run_spend
    from apps.agents_runtime.models import WorkflowRun
    from apps.agents_runtime.reasoning import create_autonomous_run, drive_autonomous_run

    from .models import AgentCharterEvalCase

    case = AgentCharterEvalCase.objects.select_related("charter__project").get(pk=case_id)
    case.last_status = AgentCharterEvalCase.Status.RUNNING
    case.save(update_fields=["last_status"])

    user = get_user_model().objects.filter(pk=user_id).first() if user_id else None
    verdict = AgentCharterEvalCase.Status.ERROR
    actual = ""
    run = None
    # Re-checked here, not only at the endpoint: a `run-all` admits the whole
    # suite in one request and the cases then run concurrently — without this, a
    # large suite could spend well past the very ceiling it runs under.
    if charter_period_spend(case.charter) >= case.charter.period_max_cost_usd:
        actual = (
            f"Not run: this charter's {case.charter.period} budget "
            f"(${case.charter.period_max_cost_usd}) is exhausted."
        )
    else:
        try:
            run = create_autonomous_run(
                case.charter, triggered_by=user, objective_override=case.objective, eval_case_id=case.id
            )
            run = drive_autonomous_run(run, triggered_by=user)
            if run.status == WorkflowRun.Status.COMPLETED:
                actual = (run.result or {}).get("answer") or ""
                passed = evaluate_success_condition_operator(case.assert_operator, actual, case.assert_value)
                verdict = AgentCharterEvalCase.Status.PASSED if passed else AgentCharterEvalCase.Status.FAILED
            else:
                # Escalated, failed, cancelled or budget-halted: the assertion is
                # not the thing that failed, so this is an ERROR, not a red
                # assertion — that distinction is what makes a pass rate readable.
                coverage = (run.result or {}).get("coverage") or ""
                actual = f"The run ended '{run.status}' without a final answer. {coverage}".strip()
        except Exception as exc:  # noqa: BLE001 — the verdict captures any failure verbatim
            actual = f"The agent run errored: {exc}"

    case.last_status = verdict
    case.last_actual = actual
    case.last_run_at = timezone.now()
    if run is not None and run.pk:
        case.last_run_id = run.pk
        case.last_critic_verdict = (run.result or {}).get("critic_verdict") or ""
        case.last_cost_usd = run_spend(run)["estimated_cost_usd"]
    case.save(
        update_fields=[
            "last_status", "last_actual", "last_run_at", "last_run_id", "last_critic_verdict", "last_cost_usd"
        ]
    )
