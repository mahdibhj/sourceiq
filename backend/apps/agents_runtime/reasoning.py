"""The autonomous reasoning loop (AUTONOMOUS_AGENT.md, autonomy level N2).

A real PERCEIVE → decide → EXECUTE → repeat → synthesize loop, driven by an
`AgentCharter`, producing a persistent `WorkflowRun(kind=autonomous)` + one
`WorkflowNodeRun` per action — the **same trace shape** as a graph run, so the
existing Ops/observability applies unchanged. **Deny by default**: only the
charter's granted (and autonomously-executable) tools are ever presented.

**v1 scope (flagged):** a plain Python loop — correct, testable, persisted.
Escalation pauses checkpoint the loop's working state on the run
(`pause_state`) and resume from it, rather than using a LangGraph *cyclic
StateGraph*. Per-run hard budgets are enforced by the runtime, and an
adversarial critic gates the loop's `finish` decision.
"""

import json

from django.utils import timezone

from apps.llm.client import LLMError, generate_structured
from apps.llm.models import LLMCallLog

from . import tool_runtime, tools
from .costs import run_spend
from .perception import relevant_catalog_context

_HISTORY_OUTPUT_CHARS = 1500
# Loop-pathology thresholds (vision §7.1/§7.5): N consecutive unproductive
# turns, or the same (tool, args) repeated N times, → stop and escalate.
_MAX_UNPRODUCTIVE = 3
_MAX_REPEAT = 3


def _charter_datasource(charter):
    """The data source an autonomous run reads: the first in the charter's
    data_scope, else the project's first — or None (execute_query then reports
    'no data source in scope')."""
    from apps.datasources.models import DataSource

    scope_ids = (charter.data_scope or {}).get("datasource_ids") or []
    if scope_ids:
        ds = DataSource.objects.filter(project=charter.project, id__in=scope_ids).first()
        if ds is not None:
            return ds
    return DataSource.objects.filter(project=charter.project).order_by("id").first()


def _executable_granted(charter):
    """Granted tools that actually have an autonomous executor in v1 (deny by
    default × the executable subset)."""
    registry = tools.registry()
    return [
        registry[slug]
        for slug in (charter.granted_tools or [])
        if slug in registry and slug in tool_runtime.AUTONOMOUS_EXECUTABLE_TOOLS
    ]


def _summarize_output(output):
    """A bounded summary of a tool result for the running history — never the
    raw payload (context would blow up over turns)."""
    if output.get("error"):
        return f"ERROR: {output['error']}"
    kind = output.get("kind")
    if kind == "get_answer":
        return json.dumps(output.get("answer") or {})[:_HISTORY_OUTPUT_CHARS]
    if kind == "execute_query":
        result = output.get("result") or {}
        return f"{result.get('row_count', 0)} rows, columns={result.get('columns', [])}"
    return json.dumps(output)[:_HISTORY_OUTPUT_CHARS]


def _tool_menu(specs):
    lines = []
    for spec in specs:
        args = ", ".join(f"{k} ({v})" for k, v in spec.args_schema.items()) or "no args"
        lines.append(f"- {spec.slug}: {spec.description} | args: {args}")
    return "\n".join(lines) or "(no executable tools granted)"


def _decide_next_action(charter, objective, perception, history, specs, run_id, triggered_by):
    """One LLM turn: given the objective, perception, what's happened so far, and
    the (granted, executable) tool menu, decide the next single action — or
    finish. Structured output, deny by default (the menu IS the whitelist).

    `objective` is passed explicitly rather than read off the charter: an eval
    run may pursue an overridden objective under the same contract."""
    prompt = (
        "You are an autonomous agent. Achieve the OBJECTIVE using only the TOOLS below, one step at a "
        "time. After each step you see its result. When the objective is met (per SUCCESS), finish with "
        "a synthesis. NEVER attempt anything in OUT OF SCOPE. Return ONLY JSON:\n"
        '{"reasoning": "...", "finish": false, '
        '"action": {"tool": "<slug from TOOLS>", "args": {...}, "intent": "..."}, '
        '"answer": "the final answer (only when finish=true)", '
        '"coverage": "what was and was NOT covered (only when finish=true)"}\n\n'
        f"OBJECTIVE:\n{objective}\n\n"
        f"SUCCESS:\n{charter.success_definition or '(not specified)'}\n\n"
        f"OUT OF SCOPE:\n{charter.out_of_scope or '(none)'}\n\n"
        f"CATALOG:\n{perception or '(none)'}\n\n"
        f"HISTORY (steps so far):\n{json.dumps(history, indent=2) if history else '(none yet)'}\n\n"
        f"TOOLS:\n{_tool_menu(specs)}"
    )
    return generate_structured(
        project=charter.project,
        task_name="agent_autonomous_decide",
        prompt=prompt,
        scope_type=LLMCallLog.ScopeType.AGENT_AUTONOMOUS,
        workflow_run_id=run_id,
        triggered_by=triggered_by,
    )


def _run_budget_exceeded(run, charter, iterations, tool_calls, started):
    """The first per-run hard ceiling that's been hit (§3, §7.2), or None.
    Enforced by the runtime **before** each new turn, never delegated to the
    model. Token/cost come from `LLMCallLog.workflow_run_id` (already wired)."""
    from django.utils import timezone

    if iterations >= charter.max_iterations:
        return "iterations"
    if tool_calls >= charter.max_tool_calls:
        return "tool calls"
    if (timezone.now() - started).total_seconds() >= charter.max_wall_clock_s:
        return "wall-clock"
    spend = run_spend(run)
    if spend["total_tokens"] >= charter.max_tokens:
        return "tokens"
    if spend["estimated_cost_usd"] >= charter.max_cost_usd:
        return "cost"
    return None


def _terminate(run, status_value, coverage, answer="", critic_verdict=None):
    from django.utils import timezone

    result = {"answer": answer, "coverage": coverage}
    if critic_verdict is not None:
        result["critic_verdict"] = critic_verdict
    run.status = status_value
    run.result = result
    run.finished_at = timezone.now()
    run.save(update_fields=["status", "result", "finished_at"])
    return run


def _evidence(history):
    """Mechanical facts from the run so far (§4.5) — an execute_query's real row
    count/columns are facts the critic weighs over the model's own say-so."""
    facts = [f"query '{h.get('intent')}': {h.get('result')}" for h in history if h.get("tool") == "execute_query"]
    return "\n".join(facts) or "(no mechanical evidence)"


def _critique(charter, answer, coverage, evidence, run_id, triggered_by):
    """The adversarial critic (§4.5) — instructed to **refute** that the answer
    meets SUCCESS, with a presumption of failure on doubt, seeing the answer +
    success definition + mechanical evidence but **not** the reasoning that
    produced it (so it judges the result, not the justification). Returns
    `{verdict: PASS|RETRY|ESCALATE|ABORT, gaps, evidence}`."""
    prompt = (
        "You are an adversarial critic. Try to REFUTE that the ANSWER meets SUCCESS. Default to a "
        "non-PASS verdict when uncertain — a plausible answer is not a correct one. Judge the ANSWER and "
        "the mechanical EVIDENCE, never any reasoning. Return ONLY JSON:\n"
        '{"verdict": "PASS|RETRY|ESCALATE|ABORT", "gaps": ["..."], "evidence": "..."}\n'
        "PASS = clearly meets SUCCESS; RETRY = fixable gaps, keep working; ESCALATE = needs a human; "
        "ABORT = cannot be met.\n\n"
        f"SUCCESS:\n{charter.success_definition or '(not specified)'}\n\n"
        f"ANSWER:\n{answer}\n\n"
        f"AGENT'S OWN COVERAGE CLAIM:\n{coverage}\n\n"
        f"MECHANICAL EVIDENCE:\n{evidence}"
    )
    return generate_structured(
        project=charter.project,
        task_name="agent_autonomous_critique",
        prompt=prompt,
        scope_type=LLMCallLog.ScopeType.AGENT_AUTONOMOUS,
        workflow_run_id=run_id,
        triggered_by=triggered_by,
    )


def _terminate_on_budget(run, charter, which, best_answer):
    """Route a per-run budget exhaustion by the charter's `on_budget_exhausted`
    (§3). ESCALATE → PAUSED (a human decides whether to extend, from the Ops
    inbox); HALT/RETURN_PARTIAL → terminal COMPLETED."""
    from .models import WorkflowRun

    note = f"{which} budget exhausted"
    disp = charter.on_budget_exhausted
    if disp == charter.OnBudgetExhausted.ESCALATE:
        return _terminate(run, WorkflowRun.Status.PAUSED, f"Escalated: {note} — awaiting a human.", best_answer)
    if disp == charter.OnBudgetExhausted.RETURN_PARTIAL:
        return _terminate(run, WorkflowRun.Status.COMPLETED, f"Partial result: {note}.", best_answer)
    return _terminate(run, WorkflowRun.Status.COMPLETED, f"Halted: {note}.", best_answer)


def _pause_for_escalation(run, reason, gaps, loop_state, best_answer):
    """Rule-triggered escalation (§5.3): checkpoint the loop's working state and
    pause, so a human can look (Ops inbox) and resume. Resumable, unlike the
    terminal PAUSED of a plain budget halt."""
    from django.utils import timezone

    from .models import WorkflowRun

    run.status = WorkflowRun.Status.PAUSED
    run.pause_state = loop_state
    run.pending_interrupt = {"reason": reason, "gaps": gaps}
    run.result = {"answer": best_answer, "coverage": f"Escalated: {reason} — awaiting a human."}
    run.finished_at = timezone.now()
    run.save(update_fields=["status", "pause_state", "pending_interrupt", "result", "finished_at"])
    return run


def _snapshot_loop_state(history, iterations, tool_calls, unproductive, critic_retries, action_counts, perception, best_answer):
    return {
        "history": history,
        "iterations": iterations,
        "tool_calls": tool_calls,
        "unproductive": unproductive,
        "critic_retries": critic_retries,
        "action_counts": action_counts,
        "perception": perception,
        "best_answer": best_answer,
    }


def create_autonomous_run(charter, triggered_by=None, objective_override="", eval_case_id=None):
    """Create the `WorkflowRun(kind=autonomous)` for a charter, pinned to its
    latest immutable version. Returns the run (status RUNNING) — the endpoint
    returns its id immediately and a Celery task drives the loop.

    `objective_override`/`eval_case_id` are set only by the eval harness; a
    production run leaves both empty and pursues the charter's objective."""
    from .models import WorkflowRun

    version = charter.versions.first()  # newest (Meta ordering) — always ≥1 (snapshotted on save)
    return WorkflowRun.objects.create(
        kind=WorkflowRun.Kind.AUTONOMOUS,
        charter_version=version,
        objective_override=objective_override or "",
        eval_case_id=eval_case_id,
    )


def drive_autonomous_run(run, triggered_by=None, max_turns=None):
    """Drive the reasoning loop on an already-created autonomous run. Records one
    `WorkflowNodeRun` per action and a final `result` synthesis."""
    from .models import WorkflowNodeRun, WorkflowRun

    charter = run.charter_version.charter if run.charter_version_id else None
    if charter is None:
        run.status = WorkflowRun.Status.FAILED
        run.finished_at = timezone.now()
        run.save(update_fields=["status", "finished_at"])
        return run

    datasource = _charter_datasource(charter)
    specs = _executable_granted(charter)
    executable_set = {s.slug for s in specs}
    # What this run pursues — the charter's objective, unless an eval case
    # overrode it. Everything else (tools, budgets, critic) stays the charter's.
    objective = run.objective_override or charter.objective

    # Resume from a checkpoint if this run was paused for escalation —
    # else start fresh. The human's guidance, if any, was appended to the seeded
    # history by resume_autonomous_run before re-dispatch.
    seed = run.pause_state or {}
    history = seed.get("history", [])
    iterations = seed.get("iterations", 0)
    tool_calls = seed.get("tool_calls", 0)
    unproductive = seed.get("unproductive", 0)
    action_counts = dict(seed.get("action_counts", {}))
    critic_retries = seed.get("critic_retries", 0)
    best_answer = seed.get("best_answer", "")
    seeded_perception = seed.get("perception")
    perception = (
        seeded_perception
        if seeded_perception is not None
        else (relevant_catalog_context(datasource, objective, triggered_by=triggered_by) if datasource else "")
    )
    started = run.started_at
    if run.pause_state is not None:  # consume the checkpoint; a fresh pause re-saves
        run.pause_state = None
        run.pending_interrupt = None
        run.save(update_fields=["pause_state", "pending_interrupt"])
    # A test-only override tightens max_iterations for a bounded loop.
    if max_turns is not None:
        charter.max_iterations = min(charter.max_iterations, max_turns)

    def _state():
        return _snapshot_loop_state(history, iterations, tool_calls, unproductive, critic_retries, action_counts, perception, best_answer)

    while True:
        # Cooperative cancel (§5.2) — a human can stop a RUNNING autonomous run;
        # it's honored at the next turn boundary (a checkpointed super-step).
        run.refresh_from_db(fields=["status"])
        if run.status == WorkflowRun.Status.CANCELLED:
            return _terminate(run, WorkflowRun.Status.CANCELLED, "Cancelled by a human.", best_answer)

        # Hard budgets are enforced by the runtime BEFORE each turn, never by
        # the model (§3). A hit routes by on_budget_exhausted.
        which = _run_budget_exceeded(run, charter, iterations, tool_calls, started)
        if which is not None:
            if charter.on_budget_exhausted == charter.OnBudgetExhausted.ESCALATE:
                return _pause_for_escalation(run, f"{which} budget exhausted", None, _state(), best_answer)
            return _terminate_on_budget(run, charter, which, best_answer)

        iterations += 1
        try:
            decision = _decide_next_action(charter, objective, perception, history, specs, run.id, triggered_by)
        except LLMError as exc:
            return _terminate(run, WorkflowRun.Status.FAILED, f"Planning failed: {exc}", best_answer)

        if not isinstance(decision, dict):
            decision = {}
        if decision.get("finish") or not decision.get("action"):
            # Constrained termination (§7.6): a finish MUST state coverage — an
            # empty one is an invalid finish, rejected rather than accepted.
            answer = str(decision.get("answer") or best_answer)
            coverage = str(decision.get("coverage") or "").strip()
            if not coverage:
                history.append({"note": "finish rejected: a coverage statement is required (§7.6)."})
                continue
            # The adversarial critic gates the finish — only PASS actually ends.
            verdict = _critique(charter, answer, coverage, _evidence(history), run.id, triggered_by)
            v = str(verdict.get("verdict") or "").upper() if isinstance(verdict, dict) else ""
            gaps = verdict.get("gaps") if isinstance(verdict, dict) else None
            if v == "PASS":
                return _terminate(run, WorkflowRun.Status.COMPLETED, coverage, answer, critic_verdict="PASS")
            if v == "ABORT":
                return _terminate(run, WorkflowRun.Status.FAILED, f"Aborted by critic. Gaps: {gaps}", answer, critic_verdict="ABORT")
            if v == "ESCALATE":
                return _pause_for_escalation(run, "critic requested escalation", gaps, _state(), answer)
            # RETRY (or an unusable verdict) → keep working, feed the gaps back;
            # bounded so a stubborn critic can't loop forever.
            critic_retries += 1
            if critic_retries >= _MAX_REPEAT:
                return _terminate(run, WorkflowRun.Status.FAILED, "Stopped: the critic kept rejecting the result.", answer, critic_verdict="RETRY")
            history.append({"critic": "RETRY", "gaps": gaps})
            continue

        action = decision.get("action") or {}
        slug = action.get("tool")
        intent = str(action.get("intent") or "")[:255]

        # Oscillation guard (§7.5): the same (tool, args) repeated → escalate.
        sig = f"{slug}:{json.dumps(action.get('args'), sort_keys=True, default=str)}"
        action_counts[sig] = action_counts.get(sig, 0) + 1
        if action_counts[sig] >= _MAX_REPEAT:
            return _pause_for_escalation(run, f"tool oscillation ({slug} repeated)", None, _state(), best_answer)

        if slug not in executable_set:
            # Deny by default: a tool not granted (or not autonomously executable)
            # is refused and stops the run rather than being attempted.
            WorkflowNodeRun.objects.create(
                run=run, node_label=intent, node_type=str(slug or "unknown"),
                status=WorkflowNodeRun.Status.FAILED, finished_at=timezone.now(),
                error_message="Tool not granted or not executable in autonomous mode.",
            )
            return _terminate(run, WorkflowRun.Status.FAILED, f"Stopped: requested ungranted tool {slug!r}.", best_answer)

        node_run = WorkflowNodeRun.objects.create(run=run, node_label=intent, node_type=slug)
        output = tool_runtime.execute_tool(
            slug=slug, args=action.get("args"), project=charter.project,
            datasource=datasource, run_id=run.id, triggered_by=triggered_by,
        )
        failed = bool(output.get("error"))
        node_run.status = WorkflowNodeRun.Status.FAILED if failed else WorkflowNodeRun.Status.COMPLETED
        node_run.output = output
        node_run.error_message = output.get("error") or ""
        node_run.finished_at = timezone.now()
        node_run.save(update_fields=["status", "output", "error_message", "finished_at"])
        tool_calls += 1

        # Non-progression guard (§7.1): N consecutive failed/empty turns → escalate.
        unproductive = unproductive + 1 if failed else 0
        if unproductive >= _MAX_UNPRODUCTIVE:
            return _pause_for_escalation(run, "no progress after repeated failures", None, _state(), best_answer)

        if output.get("kind") == "get_answer" and not failed:
            best_answer = json.dumps(output.get("answer") or {})[:_HISTORY_OUTPUT_CHARS]
        history.append({"intent": intent, "tool": slug, "args": action.get("args"), "result": _summarize_output(output)})


def resume_autonomous_run(run, human_answer=""):
    """Flip a paused (escalated) autonomous run back to RUNNING, appending the
    human's guidance to its checkpointed history. The caller then dispatches the
    drive task, which resumes from `pause_state`. Idempotent: a non-paused run is
    a no-op."""
    from .models import WorkflowRun

    if run.status != WorkflowRun.Status.PAUSED:
        return run
    seed = run.pause_state or {}
    history = seed.get("history", [])
    if human_answer:
        history.append({"human_guidance": str(human_answer)})
    seed["history"] = history
    run.pause_state = seed
    run.pending_interrupt = None
    run.status = WorkflowRun.Status.RUNNING
    run.finished_at = None
    run.save(update_fields=["pause_state", "pending_interrupt", "status", "finished_at"])
    return run


def run_autonomous(charter, triggered_by=None, max_turns=None, objective_override="", eval_case_id=None):
    """Convenience for tests/direct calls (and the eval harness): create + drive
    in one shot."""
    run = create_autonomous_run(
        charter, triggered_by=triggered_by, objective_override=objective_override, eval_case_id=eval_case_id
    )
    return drive_autonomous_run(run, triggered_by=triggered_by, max_turns=max_turns)
