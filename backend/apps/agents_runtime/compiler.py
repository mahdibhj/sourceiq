"""Django graph -> `langgraph.graph.StateGraph` (`docs/AGENTS_ENGINE.md`).
The routing contract has to express both on_success/on_failure and
if_condition's branching without structural special cases, so everything
else builds on it.

What's in this file: the compile -> invoke -> checkpoint ->
WorkflowRun/WorkflowNodeRun pipeline, the `default` edge wiring, the full
`on_success`/`on_failure` conditional-routing contract — exercised both
against synthetic test-only executors (this file's own tests) and the real
`get_answer`/`execute_query` executors (`actions.py`) — `for_each` fan-out
via LangGraph's own `Send` API, and `condition_true`/`condition_false`
routing for an
`if_condition` whose single child is a `get_answer` (mirrors
`evaluateIfCondition`, `workflow-execution-view.tsx`, which itself never
evaluates an `execute_query` child either — "both must agree," not a
regression). `group` nodes are excluded from compilation entirely. A
`repeat_until` compiles to a real
**cycle**: its `loop_body` back-edge plus its own loop router
(the only node type that puts a genuine cycle into the compiled graph).
What's deliberately NOT here yet: an `if_condition` wrapping `execute_query`,
and any container nested inside a `repeat_until` body — both raise a clear,
compile-time `UnsupportedEdgeType`/`UnsupportedLoopBody` rather than a
guessed implementation.
"""

from collections import defaultdict
from contextlib import contextmanager

from django.conf import settings
from django.utils import timezone
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.errors import GraphBubbleUp
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, RetryPolicy, Send

from apps.agents_studio.models import WorkflowEdge, WorkflowNode
from apps.agents_workspace.chat_replies import _report_step

from .actions import ACTIONS_EXECUTORS
from .http_tool import http_tool_node
from .interventions import ask_user_node, project_intervention_node
from .inputs_outputs import INPUTS_OUTPUTS_EXECUTORS
from .models import WorkflowNodeRun, WorkflowRun
from .state import AgentRunState, GetAnswerOutput, LoopFrame, PromptOutput


class NodeExecutorNotRegistered(Exception):
    """Raised at compile time, never discovered only at run time — same
    "reject at the structure, not detected at execution" posture §3.1
    already established for TypedNodeOutput violations. A workflow
    containing a node_type with no LangGraph executor registered yet (every
    node type except `prompt`, until later steps of this build) fails
    loudly here instead of silently skipping the node."""


class UnsupportedEdgeType(Exception):
    """A structurally invalid or not-yet-supported edge shape, raised at
    compile time rather than guessed at run time: `condition_true`/
    `condition_false` from anything other than an `if_condition` with a
    single evaluable `get_answer` child, and a `loop_body` edge that
    isn't a `repeat_until` body node's back-edge to its own repeat_until
    (the one cycle this engine builds)."""


class UnsupportedLoopBody(Exception):
    """A `for_each` shape this engine doesn't build yet (a deliberately
    narrow scope) — nested `for_each` (nested loops, one
    level only by design of `LoopAccumulator`), a body node
    type other than `get_answer`/`execute_query`/`custom_input`/
    `catalog_data`/`document`/`json_extraction`, `custom_input`'s own
    `incremental` sub-type (needs real cross-sibling per-iteration
    sequencing, not built yet), or a `for_each` node with its own outgoing
    edge (its one outgoing routing slot is already the Send-based dispatch
    itself). Also every structurally invalid `repeat_until`
    shape — an empty body, a nested container inside one, a missing or
    duplicate `loop_body` back-edge, a back-edge from something other than
    one of its own `get_answer` body nodes, a body node that leads nowhere,
    or a missing/invalid `max_iterations` cap. Raised at compile time, never
    guessed at run time."""


class IfConditionNotEvaluable(Exception):
    """Raised at *run* time — an `if_condition`'s branch can't be
    decided: its child errored or never ran, isn't a `get_answer` at all,
    has no `response_value` resolved, or `success_condition` itself isn't
    configured. `evaluateIfCondition` (`workflow-execution-view.tsx`)
    treats every one of these the same way — returns `null`, no branch
    highlighted — but that's a purely cosmetic no-op for a frontend that
    never drives real execution; this engine must actually route somewhere,
    so an undecidable condition fails the run loudly rather than guessing
    a default branch."""


def _prompt_node(state: AgentRunState, node: WorkflowNode) -> dict:
    """TRIGGERS' only node type today (`docs/AGENTS_ENGINE.md`). No LLM
    call — projects the run's own trigger reference into this node's own
    `node_outputs` slot, keyed by label. Falls back to a fixed key when
    unlabeled rather than an empty-string key, since exactly one Prompt node
    is guaranteed per workflow (`WorkflowGraphSaveSerializer.validate`,
    unchanged) — no collision risk the way an unlabeled ACTION node would
    have under the `(node_type, label)` addressing scheme."""
    return {
        "node_outputs": {
            node.label or "Prompt": PromptOutput(kind="prompt", message_id=state["trigger"]["message_id"]),
        }
    }


NODE_EXECUTORS = {
    WorkflowNode.NodeType.PROMPT: _prompt_node,
    **INPUTS_OUTPUTS_EXECUTORS,
    **ACTIONS_EXECUTORS,
    # project_intervention is a real interrupt() pause, overriding
    # actions.py's inert placeholder — the "draft, never decide"
    # guardrail *enforced*, not just documented.
    WorkflowNode.NodeType.PROJECT_INTERVENTION: project_intervention_node,
    # ask_user — the interactive-agent node: same interrupt()
    # primitive, aimed at the chat user.
    WorkflowNode.NodeType.ASK_USER: ask_user_node,
    # http_tool — an outbound HTTP call.
    WorkflowNode.NodeType.HTTP_TOOL: http_tool_node,
}


def _has_error(output) -> bool:
    """The generic on_success/on_failure signal — no separate status
    channel in `AgentRunState`; any `TypedNodeOutput` variant that can fail
    already carries its own `error` field (`GetAnswerOutput`/
    `ExecuteQueryOutput`, §3.1). A node type that can never fail (every
    INPUTS/OUTPUTS node) simply has no `error` key — absence means "not a
    failable node," not "unknown status.\""""
    return bool(isinstance(output, dict) and output.get("error"))


def _status_router(node_label: str, success_target: "str | None", failure_target: "str | None"):
    """Builds `add_conditional_edges`' routing function for one source
    node's on_success/on_failure pair. No `path_map` needed — the returned
    target id (or `END`) is used directly, so this closure *is* the whole
    routing contract for that node."""

    def route(state: AgentRunState) -> str:
        output = state["node_outputs"].get(node_label)
        target = failure_target if _has_error(output) else success_target
        return target or END

    return route


def _emit(run: WorkflowRun, event: dict) -> None:
    """Publish one run event onto the session's realtime channel.
    Lazily imported to keep `agents_runtime` decoupled from
    `agents_realtime` at import time, and best-effort inside
    `publish_run_event` itself — a dropped event never affects the run.
    Every event carries this run's own `id` so a client can ignore a stale
    run's late event (the session-scoped group, `consumers.py`)."""
    from apps.agents_realtime.events import publish_run_event

    publish_run_event(run.session_id, {**event, "run_id": run.id})


def _tracked(executor, node: WorkflowNode, run: WorkflowRun, assistant_message=None):
    """Wraps a node executor to also produce a real `WorkflowNodeRun` row
    per invocation (§3.3) — one row per node *execution*, not per node, so a
    ForEach iteration or retry each get their own row. A plain synchronous
    wrap; populating rows from LangGraph event listeners instead would be a
    refinement for streamed/async execution, not a change to this contract.

    `assistant_message`, when passed (a real chat reply), narrates this node starting via
    `chat_replies._report_step` — the reply's `current_step` field
    (a plain `AgentChatMessage.objects.filter(...).update(...)`)."""

    def wrapped(state: AgentRunState) -> dict:
        if assistant_message is not None:
            _report_step(assistant_message, f'Running "{node.label or node.node_type}"…')
        _emit(run, {"type": "node_started", "node_label": node.label, "node_type": node.node_type})
        node_run = WorkflowNodeRun.objects.create(
            run=run, node_label=node.label, node_type=node.node_type, status=WorkflowNodeRun.Status.RUNNING
        )
        try:
            result = executor(state, node)
        except GraphBubbleUp:
            # An `interrupt()` pause (or any LangGraph control-flow bubble),
            # not a failure — the node hasn't finished, it's waiting for a
            # human. Drop this attempt's tracking row (the
            # node re-runs from the top on resume, creating a fresh one) and
            # let LangGraph pause; never mark it failed.
            node_run.delete()
            raise
        except Exception as exc:
            node_run.status = WorkflowNodeRun.Status.FAILED
            node_run.error_message = str(exc)
            node_run.finished_at = timezone.now()
            node_run.save(update_fields=["status", "error_message", "finished_at"])
            _emit(run, {"type": "node_finished", "node_label": node.label, "node_type": node.node_type, "status": "failed"})
            raise
        node_run.status = WorkflowNodeRun.Status.COMPLETED
        node_run.finished_at = timezone.now()
        node_run.save(update_fields=["status", "finished_at"])
        _emit(run, {"type": "node_finished", "node_label": node.label, "node_type": node.node_type, "status": "completed"})
        return result

    return wrapped


def _streaming_final_tracked(node: WorkflowNode, run: WorkflowRun, assistant_message):
    """The tracked wrapper for the
    workflow's *final* Get Answer node when it's flagged `config.stream`. Same
    `WorkflowNodeRun`/`node_started`/`node_finished` bookkeeping as `_tracked`,
    but it drives `stream_get_answer_node` and, per delta:
      - publishes a `token` event on the session's realtime channel (the
        browser accumulates these into the reply bubble live), and
      - at the end, writes the assembled text straight onto the assistant
        reply as its final content — this node *owns* the chat reply, so
        `chat_reply` skips its usual `_finalize_chat_reply` for a streamed run.

    The reply content is written to the DB **once**, at completion (not per
    delta): the live view rides the cheap Redis `token` events, and the single
    final write is what a reload / `getChatSession` reads back. An empty prompt
    or an LLM error still finalizes the reply gracefully rather than leaving it
    stuck 'thinking'."""
    from apps.agents_workspace.models import AgentChatMessage

    from .actions import stream_get_answer_node

    def wrapped(state: AgentRunState) -> dict:
        if assistant_message is not None:
            _report_step(assistant_message, f'Writing the answer…')
        _emit(run, {"type": "node_started", "node_label": node.label, "node_type": node.node_type})
        node_run = WorkflowNodeRun.objects.create(
            run=run, node_label=node.label, node_type=node.node_type, status=WorkflowNodeRun.Status.RUNNING
        )

        def emit_token(delta: str) -> None:
            _emit(run, {"type": "token", "node_label": node.label, "text": delta})

        try:
            delta_dict, text = stream_get_answer_node(state, node, emit_token)
        except Exception as exc:
            node_run.status = WorkflowNodeRun.Status.FAILED
            node_run.error_message = str(exc)
            node_run.finished_at = timezone.now()
            node_run.save(update_fields=["status", "error_message", "finished_at"])
            _emit(run, {"type": "node_finished", "node_label": node.label, "node_type": node.node_type, "status": "failed"})
            raise

        node_run.status = WorkflowNodeRun.Status.COMPLETED
        node_run.finished_at = timezone.now()
        node_run.save(update_fields=["status", "finished_at"])
        _emit(run, {"type": "node_finished", "node_label": node.label, "node_type": node.node_type, "status": "completed"})

        if assistant_message is not None:
            output = (delta_dict.get("node_outputs") or {}).get(node.label) or {}
            content = text if text else (
                f"The workflow's final step couldn't produce an answer: {output.get('error')}"
                if output.get("error")
                else "The workflow's final step didn't produce anything to reply with."
            )
            AgentChatMessage.objects.filter(pk=assistant_message.id).update(
                content=content, status=AgentChatMessage.Status.FINAL, current_step=""
            )
        return delta_dict

    return wrapped


def _run_subworkflow(target_workflow, parent_run, message_id):
    """Runs `target_workflow` as a sub-workflow of `parent_run` —
    its own `WorkflowRun` (parent_run set, own langgraph_thread_id), its own
    isolated `AgentRunState`, on the parent's same session + triggering message.
    Returns `(child_run, final_state)`. A sub-workflow that pauses on an
    interrupt() raises `CallAgentError` — v1 doesn't bubble a sub-workflow pause
    through the parent. No `assistant_message` is threaded down: the sub-
    workflow never narrates chat progress or streams a reply of its own; only
    its final answer, bound by the caller, matters."""
    from apps.agents_workspace.models import AgentChatMessage

    session = parent_run.session
    real_message_id = message_id if AgentChatMessage.objects.filter(pk=message_id).exists() else None
    child_run = WorkflowRun.objects.create(
        workflow=target_workflow, session=session, message_id=real_message_id, parent_run=parent_run
    )
    initial_state: AgentRunState = {
        "node_outputs": {},
        "trigger": {"session_id": session.id, "message_id": message_id},
        "loop_stack": [],
        "repeat_counts": {},
        "run_id": child_run.id,
    }
    compiler = WorkflowCompiler(target_workflow)
    try:
        with _postgres_checkpointer() as checkpointer:
            graph = compiler.build(child_run).compile(checkpointer=checkpointer)
            config = {
                "configurable": {"thread_id": child_run.langgraph_thread_id},
                "recursion_limit": compiler.recursion_limit,
            }
            final_state = graph.invoke(initial_state, config=config)
    except Exception:
        child_run.status = WorkflowRun.Status.FAILED
        child_run.finished_at = timezone.now()
        child_run.save(update_fields=["status", "finished_at"])
        raise

    interrupts = final_state.get("__interrupt__") if isinstance(final_state, dict) else None
    if interrupts:
        child_run.status = WorkflowRun.Status.PAUSED
        child_run.save(update_fields=["status"])
        raise CallAgentError(
            f"sub-workflow {target_workflow.name!r} paused on an interrupt() — a paused sub-workflow inside a "
            "call_agent isn't supported yet."
        )

    child_run.status = WorkflowRun.Status.COMPLETED
    child_run.finished_at = timezone.now()
    child_run.save(update_fields=["status", "finished_at"])
    return child_run, final_state


def _call_agent_executor(parent_run: WorkflowRun):
    """Builds the `(state, node) -> dict` executor for a `call_agent` node.
    Resolves the target (an *active* workflow in the parent's
    own project — re-checked here, not just trusted from the save guard, since
    it may have changed to draft/archived since), runs it as a sub-workflow,
    and binds the sub-workflow's own final Get Answer answer as this node's
    output — a `GetAnswerOutput`, so a downstream node references a call_agent
    result exactly as it would a Get Answer's."""
    from apps.agents_studio.models import WorkflowDefinition, WorkflowEdge as SubEdge, WorkflowNode as SubNode
    from apps.agents_workspace.chat_replies import find_final_get_answer_node

    def run_node(state: AgentRunState, node: WorkflowNode) -> dict:
        config = node.config or {}
        target_id = config.get("target_workflow_id")
        if not target_id:
            raise CallAgentError(f"call_agent {node.label!r} has no target workflow configured.")

        target = WorkflowDefinition.objects.filter(
            pk=target_id, project_id=parent_run.workflow.project_id
        ).first()
        if target is None:
            raise CallAgentError(
                f"call_agent {node.label!r}: target workflow {target_id} isn't an agent in this project."
            )
        if target.status != WorkflowDefinition.Status.ACTIVE:
            raise CallAgentError(
                f"call_agent {node.label!r}: target workflow {target.name!r} is no longer active "
                f"(status {target.status!r})."
            )

        _child_run, sub_state = _run_subworkflow(target, parent_run, state["trigger"]["message_id"])

        # Output binding (v1): the sub-workflow's single final Get Answer node,
        # same rule the chat reply itself uses (find_final_get_answer_node).
        sub_nodes = list(SubNode.objects.filter(workflow=target))
        sub_edges = list(SubEdge.objects.filter(workflow=target))
        final_node = find_final_get_answer_node(
            [n for n in sub_nodes if n.node_type == SubNode.NodeType.GET_ANSWER],
            sub_edges,
            {n.id: n for n in sub_nodes},
        )
        bound = (sub_state.get("node_outputs") or {}).get(final_node.label) if final_node is not None else None
        if isinstance(bound, dict) and bound.get("kind") == "get_answer":
            return {
                "node_outputs": {
                    node.label: GetAnswerOutput(
                        kind="get_answer", answer=bound.get("answer") or {}, error="",
                        response_value=bound.get("response_value"),
                    )
                }
            }
        # No unambiguous final answer to bind — a real, empty result (never an
        # error): the sub-workflow ran, it just has no single final Get Answer.
        return {"node_outputs": {node.label: GetAnswerOutput(kind="get_answer", answer={}, error="", response_value=None)}}

    return run_node


def _looped_tracked(executor, node: WorkflowNode, run: WorkflowRun):
    """The variant of `_tracked` for a `for_each` **body** node —
    reached only via a `Send` (never a static edge, see `WorkflowCompiler`'s
    own docstring on why), so this call's own iteration index is read from
    `state["loop_stack"]`'s innermost frame (pushed by the dispatch function
    that Sent here) rather than being a compile-time constant.

    Rewraps the executor's own single `node_outputs[label]` entry as a
    `LoopContribution` before returning — required so `merge_node_outputs`
    *accumulates* every iteration's own contribution instead of
    each Send simply overwriting the same label — the same reducer-wiring
    pitfall already guarded against for the top-level case, which would
    otherwise silently resurface here for every looped node."""

    def wrapped(state: AgentRunState) -> dict:
        iteration_index = state["loop_stack"][-1]["index"]
        _emit(run, {"type": "node_started", "node_label": node.label, "node_type": node.node_type, "loop_index": iteration_index})
        node_run = WorkflowNodeRun.objects.create(
            run=run, node_label=node.label, node_type=node.node_type, status=WorkflowNodeRun.Status.RUNNING,
            loop_index=iteration_index,
        )
        try:
            result = executor(state, node)
        except Exception as exc:
            node_run.status = WorkflowNodeRun.Status.FAILED
            node_run.error_message = str(exc)
            node_run.finished_at = timezone.now()
            node_run.save(update_fields=["status", "error_message", "finished_at"])
            _emit(run, {"type": "node_finished", "node_label": node.label, "node_type": node.node_type, "status": "failed", "loop_index": iteration_index})
            raise
        node_run.status = WorkflowNodeRun.Status.COMPLETED
        node_run.finished_at = timezone.now()
        node_run.save(update_fields=["status", "finished_at"])
        _emit(run, {"type": "node_finished", "node_label": node.label, "node_type": node.node_type, "status": "completed", "loop_index": iteration_index})
        node_outputs = result.get("node_outputs") or {}
        return {
            "node_outputs": {
                label: {"kind": "loop_contribution", "index": iteration_index, "value": value}
                for label, value in node_outputs.items()
            }
        }

    return wrapped


def _for_each_marker_node(state: AgentRunState, node: WorkflowNode) -> dict:
    """A `for_each` or `if_condition`'s own node function — writes nothing
    to `node_outputs` (neither is ever itself a Workflow Input source; a
    nested node reads its current loop item straight from
    `state["loop_stack"]`, `actions.py`'s own `for_each` branch, and an
    `if_condition`'s real decision is evaluated against its *child's* own
    output, never its own). Its real behavior is the `Send`-based dispatch
    or condition routing wired via `add_conditional_edges`/`add_edge` right
    after it (`WorkflowCompiler.build`) — this is only what LangGraph needs
    to have a real registered node to route from."""
    return {}


def _stage_barrier_noop(state: AgentRunState) -> dict:
    """The synthetic barrier node between two of a `for_each`'s dispatch
    stages (there are four) — every
    `Send` from the *earlier* stage converges here (LangGraph's own
    map-reduce convergence: a shared next node runs once, after every
    parallel branch from the same superstep finishes), which is what lets
    the *next* stage's own dispatch safely assume every earlier stage's
    node has already written its own per-item output. Never gets its own
    `WorkflowNodeRun` row — an implementation detail of this compiler, not
    a real Studio node."""
    return {}


def _enclosing_structural_container(node: WorkflowNode, all_nodes_by_id: dict):
    """Finds a node's enclosing structural container — walks `parent_node` through any number of GROUP
    containers, stopping at the first FOR_EACH, IF_CONDITION **or**
    REPEAT_UNTIL found (returns that node, or `None`). Needs the *full* node
    set (GROUP included) to walk through, unlike everything else in this
    compiler — a GROUP-nested node's parent chain would otherwise dead-end at
    an excluded id."""
    current = all_nodes_by_id.get(node.parent_node_id) if node.parent_node_id else None
    while current is not None:
        if current.node_type in (
            WorkflowNode.NodeType.FOR_EACH,
            WorkflowNode.NodeType.IF_CONDITION,
            WorkflowNode.NodeType.REPEAT_UNTIL,
        ):
            return current
        if current.node_type != WorkflowNode.NodeType.GROUP:
            return None
        current = all_nodes_by_id.get(current.parent_node_id) if current.parent_node_id else None
    return None


def evaluate_success_condition_operator(operator: str, actual, expected: str) -> bool:
    """Field-for-field, case-for-case Python mirror of
    `evaluateSuccessConditionOperator` (`workflow-execution-view.tsx`) —
    keep the two in sync if either changes, same posture as
    `catalog_filter.py`'s own mirror of `catalogFilter.ts`. `gte`/`lte`/
    `lt`/`gt` coerce both sides to a number (a non-numeric side is simply
    not-met, never an error); every other operator compares as strings."""
    if operator in ("gte", "lte", "lt", "gt"):
        try:
            actual_num = float(actual)
            expected_num = float(expected)
        except (TypeError, ValueError):
            return False
        if operator == "gte":
            return actual_num >= expected_num
        if operator == "lte":
            return actual_num <= expected_num
        if operator == "lt":
            return actual_num < expected_num
        return actual_num > expected_num
    actual_str = str(actual)
    if operator == "equals":
        return actual_str == expected
    if operator == "contains":
        return expected in actual_str
    if operator == "starts_with":
        return actual_str.startswith(expected)
    return actual_str.endswith(expected)  # ends_with


def _if_condition_router(child_label: str, success_condition: dict, true_target: "str | None", false_target: "str | None"):
    """Builds `add_conditional_edges`' routing function for one
    `if_condition`'s single child — attached to the *child's* own node
    (not the `if_condition` node itself, which only has a static edge into
    it), since the real `response_value` this evaluates only exists once
    the child has actually run. Mirrors `evaluateIfCondition`
    (`workflow-execution-view.tsx`) exactly, except a `null` there (not
    evaluable) raises `IfConditionNotEvaluable` here instead of silently
    leaving a branch unhighlighted — this engine must actually pick a
    target, never guess one."""

    def route(state: AgentRunState) -> str:
        output = state["node_outputs"].get(child_label)
        if output is None or output.get("kind") != "get_answer":
            raise IfConditionNotEvaluable(f"if_condition child {child_label!r} isn't a get_answer output.")
        response_value = output.get("response_value")
        if response_value is None:
            raise IfConditionNotEvaluable(f"if_condition child {child_label!r} has no response_value resolved.")
        operator = success_condition.get("operator")
        expected = success_condition.get("value")
        if not operator or expected is None:
            raise IfConditionNotEvaluable("if_condition has no success_condition configured.")
        met = evaluate_success_condition_operator(operator, response_value, expected)
        target = true_target if met else false_target
        return target or END

    return route


class CallAgentError(Exception):
    """A `call_agent` node couldn't invoke its sub-workflow —
    an explicit run failure, never a silent skip. Covers: no target configured;
    a target that isn't an active workflow in this project (changed to
    draft/archived, deleted, or — structurally impossible past the save guard,
    but re-checked at run time — cross-project); and a sub-workflow that
    *pauses* on an interrupt(), which v1 doesn't support inside a call_agent
    (`ask_user`/`project_intervention` in a sub-workflow raises here rather
    than trying to bubble the pause through the parent — a tracked v1 gap,
    documented, not silently mishandled)."""


class RepeatUntilExceededCap(Exception):
    """Raised at *run* time — a `repeat_until` reached its
    `max_iterations` cap without its `repeat_condition` ever being met. A hard
    failure by design: a loop that would never converge stops at the cap with
    an explicit failed status, never a silent exit with a half-done result and
    never a run that spins forever. Mirrors `IfConditionNotEvaluable`'s posture
    (an undecidable/exhausted loop fails the run loudly, never guesses)."""


def _repeat_increment_node(repeat_until_label: str):
    """The bookkeeping node on a `repeat_until`'s body-entry path — bumps this
    loop's started-pass count by one before each body pass. A plain state
    write: no `node_outputs` (it's never a Workflow Input source) and no
    `WorkflowNodeRun` row (loop plumbing, not a user node the Executor should
    show). `repeat_counts` has no reducer — only this node writes it, and a
    `repeat_until` body is sequential (never a parallel fan-out), so a
    read-modify-write of the whole dict is race-free."""

    def increment(state: AgentRunState) -> dict:
        counts = dict(state.get("repeat_counts") or {})
        counts[repeat_until_label] = counts.get(repeat_until_label, 0) + 1
        return {"repeat_counts": counts}

    return increment


def _repeat_until_router(evaluated_label, repeat_condition, max_iterations, repeat_until_label, loop_target, exit_target):
    """Builds `add_conditional_edges`' routing for a `repeat_until` node itself
    (§7) — the one node type that closes a real cycle. Evaluated against the
    loop-tail `get_answer`'s `response_value` (the back-edge source), reusing
    `evaluate_success_condition_operator` exactly as `if_condition` does:
      - condition **met** → the exit target (or `END`);
      - **not met** and under the cap → `loop_target` (the increment node → another body pass);
      - **not met** and at the cap → `RepeatUntilExceededCap` (the run fails).
    On the very first pass the evaluated node hasn't run, so its output is
    absent → not met → the body always runs at least once. An unconfigured/
    unresolvable condition simply stays not-met and is bounded by the cap —
    never an infinite loop."""

    def route(state: AgentRunState) -> str:
        output = state["node_outputs"].get(evaluated_label)
        met = False
        if output is not None and output.get("kind") == "get_answer":
            response_value = output.get("response_value")
            operator = (repeat_condition or {}).get("operator")
            expected = (repeat_condition or {}).get("value")
            if response_value is not None and operator and expected is not None:
                met = evaluate_success_condition_operator(operator, response_value, expected)
        if met:
            return exit_target or END
        count = (state.get("repeat_counts") or {}).get(repeat_until_label, 0)
        if count >= max_iterations:
            raise RepeatUntilExceededCap(
                f"repeat_until {repeat_until_label!r} hit its max_iterations cap ({max_iterations}) "
                "without its repeat_condition being met."
            )
        return loop_target

    return route


def _loop_items_source_node(for_each_node: WorkflowNode, nodes_by_id: dict, edges):
    """The `get_answer` node feeding a `for_each`'s items (an incoming
    edge's source), or `None` — resolved once at compile time."""
    incoming_source_ids = {e.source_node_id for e in edges if e.target_node_id == for_each_node.id}
    for node_id in incoming_source_ids:
        n = nodes_by_id.get(node_id)
        if n is not None and n.node_type == WorkflowNode.NodeType.GET_ANSWER:
            return n
    return None


def _resolve_for_each_items(source_label: "str | None", items_key: "str | None", state: AgentRunState):
    """The real array at this `for_each`'s `loop_items.key`, read from its
    resolved source node's already-written `node_outputs` entry — never a
    Studio-time sample. `source_label`/`items_key` are resolved once at
    compile time (`_loop_items_source_node`, the for_each's own config) and
    baked into the dispatch closures below; only the actual answer is read
    at run time."""
    if not source_label or not items_key:
        return None
    output = state["node_outputs"].get(source_label)
    if output is None or output.get("kind") != "get_answer":
        return None
    value = (output.get("answer") or {}).get(items_key)
    return value if isinstance(value, list) else None


def _for_each_stage_dispatch(for_each_node: WorkflowNode, stage_ids, next_stage_id, source_label, items_key, assistant_message=None, on_empty_id=None):
    """One of the first three (per-item) stages of a `for_each`'s dispatch
    chain — a reusable N-stage builder, since `catalog_data`'s
    Filter needs a third stage and the Incremental Variable a fourth (that
    fourth one is different enough — it computes once, not per item — to
    get its own dispatch builder, `_for_each_final_stage_dispatch`, below).
    `Send`s one per (item, node) in `stage_ids`, or — when this stage has no
    nodes at all — a single pass-through `Send` to `next_stage_id` so a
    later stage's own dispatch still fires. An unresolved/empty
    `loop_items` array dispatches nothing at all from the *first* stage —
    no later stage is ever reached — the same "empty loop, zero
    iterations, not a failure" posture.
    Narrated once per dispatch, never per iteration: a
    ForEach's own iterations run concurrently, so there's no single
    "current" one to name.

    Stage order (earliest to latest), and why: `json_extraction` first — it
    depends on nothing but `loop_stack`, always safe immediately — then
    every other non-`execute_query`, non-Incremental-Variable node
    (`get_answer`, `custom_input`, `catalog_data`, `document`), whose
    Filter may need that `json_extraction`'s own per-item value already
    written — then `execute_query`, which may need a sibling `get_answer`'s
    Response Value — then, last of all, the Incremental Variable stage
    (`_for_each_final_stage_dispatch`), which may depend on *either* of the
    two stages before it. Each stage boundary is a real graph barrier
    (`_stage_barrier_noop`), not an assumption about `Send` ordering within
    one wave — LangGraph gives no ordering guarantee between parallel
    branches of the *same* dispatch."""

    def dispatch(state: AgentRunState):
        items = _resolve_for_each_items(source_label, items_key, state)
        if not items:
            # An empty/unresolved loop runs zero iterations — but if this is
            # the entry dispatch (the for_each's own node) and a post-loop
            # continuation exists (`on_empty_id`), flow straight to it so a
            # "loop, else final answer" workflow still produces its final
            # answer. A later stage's empty check simply ends its branch.
            return [Send(on_empty_id, state)] if on_empty_id else []
        if stage_ids:
            if assistant_message is not None:
                _report_step(
                    assistant_message,
                    f'Running across {len(items)} item{"" if len(items) == 1 else "s"} in "{for_each_node.label}"…',
                )
            return [
                Send(node_id, {**state, "loop_stack": [*state["loop_stack"], LoopFrame(node_label=for_each_node.label, index=index, item=item)]})
                for index, item in enumerate(items)
                for node_id in stage_ids
            ]
        if next_stage_id is not None:
            # This stage has no nodes of its own — a later stage's dispatch
            # still needs to fire, so a single pass-through Send reaches it
            # (that stage does its own per-item iteration once triggered).
            return [Send(next_stage_id, state)]
        return []

    return dispatch


def _for_each_final_stage_dispatch(stage_ids, next_id):
    """Stage C's own dispatch — Incremental Variable
    nodes, a single `Send` per node, never per item. Unlike every earlier
    stage, no `loop_stack` frame is pushed at all: an Incremental Variable's
    whole job is reading *every* iteration's already-completed history
    (`inputs_outputs.py`'s own `_incremental_custom_input_node`), so there's
    no single "this iteration" to name for it.

    When Stage C is empty, passes straight through to `next_id` (the
    loop-done barrier) so a `for_each`'s post-loop continuation still fires
    even with no Incremental Variable — the same pass-through the per-item
    stages already do."""

    def dispatch(state: AgentRunState):
        if stage_ids:
            return [Send(node_id, state) for node_id in stage_ids]
        return [Send(next_id, state)]

    return dispatch


def _repeat_count_key(repeat_until: WorkflowNode) -> str:
    """`repeat_counts`' key for one repeat_until — its label, falling back to
    an id-derived key when unlabeled, so two unlabeled loops in the same
    workflow can never share (and corrupt) a single counter."""
    return repeat_until.label or f"__repeat_until_{repeat_until.id}"


# LangGraph's own default super-step ceiling. A cycle-free graph never comes
# near it; a repeat_until's worst case is added on top (see `build`).
_DEFAULT_RECURSION_LIMIT = 25
# Super-steps one body pass costs beyond its own nodes: the repeat_until
# marker re-entry, its router, and the increment node — rounded up.
_REPEAT_STEPS_PER_ITERATION = 4


def _is_incremental_custom_input(node: WorkflowNode) -> bool:
    return node.node_type == WorkflowNode.NodeType.CUSTOM_INPUT and (node.config or {}).get("input_type") == "incremental"


# The three structural containers that compile to routing rather than to a
# NODE_EXECUTORS lookup — each gets `_for_each_marker_node` as its registered
# node function and its real behavior wired separately (Send dispatch,
# condition routing, or — REPEAT_UNTIL — the loop router).
_CONTAINER_NODE_TYPES = (
    WorkflowNode.NodeType.FOR_EACH,
    WorkflowNode.NodeType.IF_CONDITION,
    WorkflowNode.NodeType.REPEAT_UNTIL,
)


_SUPPORTED_LOOP_BODY_TYPES = {
    WorkflowNode.NodeType.GET_ANSWER,
    WorkflowNode.NodeType.EXECUTE_QUERY,
    WorkflowNode.NodeType.CUSTOM_INPUT,
    WorkflowNode.NodeType.CATALOG_DATA,
    WorkflowNode.NodeType.DOCUMENT,
    WorkflowNode.NodeType.JSON_EXTRACTION,
}


# ACTION node types that honor a `retry_policy` (a shared ACTION
# attribute). Deliberately excludes `ask_user`/`project_intervention`: retrying
# a pause that waits for a human is meaningless, so the field doesn't even exist in their inspector schema, and it's
# never applied here even if a hand-written config carried one. INPUTS/OUTPUTS
# nodes (catalog_data/document/custom_input/json_extraction) are pure/
# deterministic — nothing transient to retry — so they're out too.
_RETRYABLE_NODE_TYPES = {
    WorkflowNode.NodeType.GET_ANSWER,
    WorkflowNode.NodeType.EXECUTE_QUERY,
    WorkflowNode.NodeType.FILTER_RELEVANT_ITEMS,
    WorkflowNode.NodeType.CHUNK_INPUT,
    WorkflowNode.NodeType.CALL_AGENT,
    WorkflowNode.NodeType.HTTP_TOOL,
}


def _retry_policy_for(node: WorkflowNode):
    """Maps a retryable ACTION node's `config.retry_policy`
    (`{max_attempts, backoff_seconds}`) onto a `langgraph.types.RetryPolicy`,
    or None when unset (the default — one attempt, no retry). `retry_on` is
    every `Exception`: a well-behaved node here only *raises* on a genuinely
    unexpected/transient error (get_answer/execute_query catch a real LLM/query
    failure and route it via on_failure instead of raising), so "retry on any
    raised exception" is exactly "retry a transient blip, not a business
    outcome". `max_attempts` counts the first try, matching LangGraph's own
    semantics and the inspector's own wording."""
    if node.node_type not in _RETRYABLE_NODE_TYPES:
        return None
    policy = (node.config or {}).get("retry_policy")
    if not policy:
        return None
    max_attempts = policy.get("max_attempts")
    if not isinstance(max_attempts, int) or isinstance(max_attempts, bool) or max_attempts < 2:
        # A retry_policy that wouldn't actually retry (missing/1/invalid) is a
        # no-op, not an error — same "unconfigured just means default" posture
        # as everywhere else.
        return None
    backoff = policy.get("backoff_seconds", 0.5)
    try:
        initial_interval = max(0.0, float(backoff))
    except (TypeError, ValueError):
        initial_interval = 0.5
    return RetryPolicy(max_attempts=max_attempts, initial_interval=initial_interval, retry_on=(Exception,))


class WorkflowCompiler:
    """Compiles one `WorkflowDefinition`'s *current* graph into a runnable
    `CompiledStateGraph`. A fresh compile per run, never cached or reused
    across saves — a run's own compiled graph is frozen at the moment it
    starts, immune to later edits to the same workflow (§11's "migration
    mid-run" mitigation is a property of *calling this once per run*, not
    of anything inside this class)."""

    def __init__(self, workflow, node_executors=None, assistant_message=None, stream_final_node_id=None):
        self.workflow = workflow
        # The id of the workflow's final Get Answer node when it's
        # flagged config.stream (chat_reply resolves it). That one node gets the
        # streaming wrapper (`_streaming_final_tracked`) instead of the plain
        # `_tracked`, so its reply streams token by token onto the chat. None
        # (every test/non-chat caller, and any final node not flagged) → the
        # ordinary structured path, unchanged.
        self.stream_final_node_id = stream_final_node_id
        # Overridable for tests — proves the compiler's generic edge/node
        # mechanics without needing real ACTION node executors.
        # Production code never passes this.
        self.node_executors = node_executors if node_executors is not None else NODE_EXECUTORS
        # The chat's own assistant reply, when this compile is driving a
        # real chat turn — threaded down to every node's
        # own `_tracked`/`_looped_tracked` wrap and each for_each's dispatch
        # function for live `current_step` narration. `None` in every test
        # and in any other non-chat caller — narration is then simply
        # skipped, never a required parameter.
        self.assistant_message = assistant_message
        # Set by `build()` — LangGraph's super-step ceiling for this graph,
        # raised above its default only when a repeat_until's cycle needs it
        # Read by `_drive` right after building.
        self.recursion_limit = _DEFAULT_RECURSION_LIMIT

    def build(self, run: WorkflowRun) -> StateGraph:
        # The *full* node set (GROUP included) only for walking parent_node
        # chains (`_enclosing_structural_container`) — everything else below
        # works off `nodes`/`node_ids`/`edges`, which exclude GROUP.
        all_nodes = list(self.workflow.nodes.all())
        all_nodes_by_id = {n.id: n for n in all_nodes}
        nodes = [n for n in all_nodes if n.node_type != WorkflowNode.NodeType.GROUP]
        nodes_by_id = {n.id: n for n in nodes}
        node_ids = set(nodes_by_id)
        edges = [e for e in self.workflow.edges.all() if e.source_node_id in node_ids and e.target_node_id in node_ids]

        edges_by_source = defaultdict(list)
        for edge in edges:
            edges_by_source[edge.source_node_id].append(edge)

        enclosing_container = {n.id: _enclosing_structural_container(n, all_nodes_by_id) for n in nodes}
        body_nodes_by_for_each = defaultdict(list)
        children_by_if_condition = defaultdict(list)
        # A repeat_until's body is a real subgraph (its nodes wired by their own
        # edges), unlike a for_each body (parallel fan-out) or an if_condition
        # child (single, no edges) — so it's grouped separately and its nodes
        # go through the ordinary edge-wiring below, not a Send/route dispatch.
        body_nodes_by_repeat_until = defaultdict(list)
        for n in nodes:
            container = enclosing_container[n.id]
            if container is None:
                continue
            if container.node_type == WorkflowNode.NodeType.FOR_EACH:
                body_nodes_by_for_each[container.id].append(n)
            elif container.node_type == WorkflowNode.NodeType.REPEAT_UNTIL:
                body_nodes_by_repeat_until[container.id].append(n)
            else:
                children_by_if_condition[container.id].append(n)
        top_level_nodes = [n for n in nodes if enclosing_container[n.id] is None]
        for_each_nodes = [n for n in top_level_nodes if n.node_type == WorkflowNode.NodeType.FOR_EACH]
        if_condition_nodes = [n for n in top_level_nodes if n.node_type == WorkflowNode.NodeType.IF_CONDITION]
        repeat_until_nodes = [n for n in top_level_nodes if n.node_type == WorkflowNode.NodeType.REPEAT_UNTIL]
        # repeat_until body nodes are wired by the ordinary top-level edge loop
        # (they form a real subgraph); collected here so that loop can iterate
        # them alongside top_level_nodes.
        repeat_until_body_nodes = [n for ru in repeat_until_nodes for n in body_nodes_by_repeat_until.get(ru.id, [])]
        graph = StateGraph(AgentRunState)

        # Top-level nodes — a plain NODE_EXECUTORS registration, except
        # FOR_EACH/IF_CONDITION/REPEAT_UNTIL get a no-op marker instead of a
        # NODE_EXECUTORS lookup (their real behavior is the Send-based
        # dispatch / condition routing wired below, not a plain
        # (state, node) -> dict function).
        for node in top_level_nodes:
            if node.node_type in _CONTAINER_NODE_TYPES:
                graph.add_node(str(node.id), _tracked(_for_each_marker_node, node, run, self.assistant_message))
                continue
            # The flagged final Get Answer node streams its reply —
            # a distinct wrapper, not a NODE_EXECUTORS lookup, since it drives
            # the plain-text streaming path and writes the chat reply itself.
            # retry_policy — applied to every retryable ACTION node
            # here (top-level), including the two special-cased ones below.
            retry_policy = _retry_policy_for(node)
            if node.id == self.stream_final_node_id and node.node_type == WorkflowNode.NodeType.GET_ANSWER:
                graph.add_node(
                    str(node.id), _streaming_final_tracked(node, run, self.assistant_message), retry_policy=retry_policy
                )
                continue
            # call_agent — a distinct executor built here rather than a
            # NODE_EXECUTORS entry, since it needs the parent run (for the child
            # run's parent_run FK and its session/project).
            if node.node_type == WorkflowNode.NodeType.CALL_AGENT:
                graph.add_node(
                    str(node.id), _tracked(_call_agent_executor(run), node, run, self.assistant_message),
                    retry_policy=retry_policy,
                )
                continue
            executor = self.node_executors.get(node.node_type)
            if executor is None:
                raise NodeExecutorNotRegistered(
                    f"No LangGraph executor registered yet for node_type={node.node_type!r} (label={node.label!r})."
                )
            graph.add_node(str(node.id), _tracked(executor, node, run, self.assistant_message), retry_policy=retry_policy)

        # for_each body nodes — registered too, but wrapped for
        # loop-contribution accumulation instead of plain top-level
        # tracking, and reached only via their enclosing for_each's own Send
        # dispatch, never a static edge — nested nodes carry no meaningful
        # edges (every nested node of the right type runs regardless of any
        # edge between them); parent_node containment is the only real
        # relationship (`docs/AGENTS_ENGINE.md`).
        for for_each in for_each_nodes:
            for body_node in body_nodes_by_for_each.get(for_each.id, []):
                if body_node.node_type not in _SUPPORTED_LOOP_BODY_TYPES:
                    # Also how a nested for_each (nested loops — one level
                    # only by design of LoopAccumulator) gets caught:
                    # FOR_EACH isn't in _SUPPORTED_LOOP_BODY_TYPES either, so
                    # it shows up here as just another unsupported body type,
                    # never silently compiled.
                    raise UnsupportedLoopBody(
                        f"for_each {for_each.label!r}: nested node type {body_node.node_type!r} "
                        f"(label={body_node.label!r}) isn't supported as a loop body node yet."
                    )
                executor = self.node_executors.get(body_node.node_type)
                if executor is None:
                    raise NodeExecutorNotRegistered(
                        f"No LangGraph executor registered yet for node_type={body_node.node_type!r} "
                        f"(label={body_node.label!r})."
                    )
                if _is_incremental_custom_input(body_node):
                    # An Incremental Variable computes
                    # *once*, over the whole already-completed loop — not
                    # once per item like every other body node — so it's
                    # registered plain (`_tracked`, with live narration too)
                    # rather than wrapped for per-iteration LoopContribution
                    # accumulation, and reached via Stage C's own single
                    # Send per node below, not a per-item one.
                    graph.add_node(str(body_node.id), _tracked(executor, body_node, run, self.assistant_message))
                else:
                    graph.add_node(str(body_node.id), _looped_tracked(executor, body_node, run))

        # repeat_until body nodes — registered *plain* (`_tracked`,
        # exactly like a top-level node), not `_looped_tracked`: a
        # repeat_until body is a sequential subgraph, never a parallel
        # fan-out, so there is no loop frame to read an index from and no
        # per-iteration `LoopContribution` to accumulate. Each pass simply
        # overwrites its own `node_outputs` label — which is precisely what
        # the router needs (it evaluates the *latest* tail answer) and what
        # a downstream Workflow Input reference means after the loop ("the
        # value the last iteration produced"). The per-iteration record lives
        # in `repeat_counts` and in one `WorkflowNodeRun` row per pass.
        for repeat_until in repeat_until_nodes:
            for body_node in body_nodes_by_repeat_until.get(repeat_until.id, []):
                if body_node.node_type in _CONTAINER_NODE_TYPES:
                    # Nested containers inside a repeat_until are out of scope
                    # in v1 (`state.py`'s own `repeat_counts` note: a nested
                    # repeat_until would carry its count across activations) —
                    # rejected here rather than silently miscompiled.
                    raise UnsupportedLoopBody(
                        f"repeat_until {repeat_until.label!r}: a nested {body_node.node_type!r} container "
                        f"(label={body_node.label!r}) isn't supported as a repeat_until body node yet."
                    )
                executor = self.node_executors.get(body_node.node_type)
                if executor is None:
                    raise NodeExecutorNotRegistered(
                        f"No LangGraph executor registered yet for node_type={body_node.node_type!r} "
                        f"(label={body_node.label!r})."
                    )
                graph.add_node(str(body_node.id), _tracked(executor, body_node, run, self.assistant_message))

        # if_condition's single child — a plain top-level-style
        # registration (`_tracked`, no looping — an if_condition never
        # iterates), just reached via a static edge from its if_condition
        # rather than being counted among `top_level_nodes`. Restricted to
        # `get_answer` only (matching `evaluateIfCondition`'s own current
        # real behavior — it never evaluates an `execute_query` child
        # either, "both must agree" per this step's own scope) — an
        # `execute_query` child is DB-legal (`WorkflowGraphSaveSerializer`)
        # but not yet buildable here.
        for if_condition in if_condition_nodes:
            children = children_by_if_condition.get(if_condition.id, [])
            if len(children) > 1:
                raise UnsupportedEdgeType(f"if_condition {if_condition.label!r} has more than one child.")
            if children and children[0].node_type != WorkflowNode.NodeType.GET_ANSWER:
                raise UnsupportedEdgeType(
                    f"if_condition {if_condition.label!r}: a {children[0].node_type!r} child isn't evaluable yet "
                    "(evaluateIfCondition itself only ever evaluates a get_answer child)."
                )
            if children:
                child = children[0]
                if edges_by_source.get(child.id):
                    raise UnsupportedEdgeType(
                        f"if_condition {if_condition.label!r}'s child {child.label!r} has its own outgoing "
                        "edge(s) — not supported yet; its only outgoing routing today is the if_condition's own "
                        "condition_true/condition_false pair."
                    )
                executor = self.node_executors.get(child.node_type)
                if executor is None:
                    raise NodeExecutorNotRegistered(
                        f"No LangGraph executor registered yet for node_type={child.node_type!r} (label={child.label!r})."
                    )
                graph.add_node(str(child.id), _tracked(executor, child, run, self.assistant_message))

        prompt_nodes = [n for n in top_level_nodes if n.node_type == WorkflowNode.NodeType.PROMPT]
        if len(prompt_nodes) != 1:
            raise ValueError(f"Expected exactly one Prompt node, found {len(prompt_nodes)}.")
        graph.add_edge(START, str(prompt_nodes[0].id))

        # Top-level nodes *and* repeat_until body nodes share this loop: a
        # repeat_until body is a real subgraph wired by its own edges, so its
        # nodes need exactly the same default/on_success/on_failure treatment
        # as a top-level node (unlike a for_each body or an if_condition
        # child, which are reached only by Send/route dispatch).
        for node in top_level_nodes + repeat_until_body_nodes:
            if node.node_type in _CONTAINER_NODE_TYPES:
                continue  # wired separately below (Send dispatch / condition routing / loop router)

            node_container = enclosing_container.get(node.id)
            outgoing = edges_by_source.get(node.id, [])
            by_type = defaultdict(list)
            for edge in outgoing:
                by_type[edge.edge_type].append(edge)

            if WorkflowEdge.EdgeType.CONDITION_TRUE in by_type or WorkflowEdge.EdgeType.CONDITION_FALSE in by_type:
                raise UnsupportedEdgeType(
                    f"condition_true/condition_false edges are only supported from an if_condition node — "
                    f"node {node.label!r} isn't one."
                )
            # The one genuine cycle this engine builds: a `loop_body`
            # edge from a repeat_until body node back to its *own* enclosing
            # repeat_until. Wired as a plain edge — that back-edge is the cycle,
            # and the repeat_until's own router (below) is what decides, on each
            # re-entry, whether to run the body again or leave. Any other shape
            # of loop_body edge stays unsupported rather than guessed at.
            back_edges = []
            for edge in by_type.get(WorkflowEdge.EdgeType.LOOP_BODY, []):
                target = nodes_by_id.get(edge.target_node_id)
                if (
                    node_container is not None
                    and node_container.node_type == WorkflowNode.NodeType.REPEAT_UNTIL
                    and target is not None
                    and target.id == node_container.id
                ):
                    back_edges.append(edge)
                    continue
                raise UnsupportedEdgeType(
                    f"a loop_body edge is only supported from a repeat_until body node back to its own "
                    f"repeat_until — node {node.label!r} doesn't match that shape."
                )

            success_edges = by_type.get(WorkflowEdge.EdgeType.ON_SUCCESS, [])
            failure_edges = by_type.get(WorkflowEdge.EdgeType.ON_FAILURE, [])
            if success_edges or failure_edges:
                success_target = str(success_edges[0].target_node_id) if success_edges else None
                failure_target = str(failure_edges[0].target_node_id) if failure_edges else None
                graph.add_conditional_edges(str(node.id), _status_router(node.label, success_target, failure_target))

            # A static edge whose *target* is a for_each/if_condition body node
            # is ignored, exactly as body nodes' own *outgoing* edges are:
            # a body node is only ever reachable via its container's Send/route
            # dispatch (with a loop frame), never a plain edge — statically
            # invoking one would run it with an empty loop_stack (a real
            # IndexError, e.g. for a workflow whose data-flow edges point a
            # top-level node at a loop body). The body node still
            # runs, via its loop; only the meaningless static edge is dropped.
            wired_any = bool(success_edges or failure_edges)
            for edge in back_edges:
                graph.add_edge(str(node.id), str(edge.target_node_id))
                wired_any = True
            for edge in by_type.get(WorkflowEdge.EdgeType.DEFAULT, []):
                target_container = enclosing_container.get(edge.target_node_id)
                # An edge *into* a container's body is only meaningful from
                # inside that same body (a repeat_until subgraph's own
                # sequencing). From anywhere else it's dropped: a for_each /
                # if_condition body is reachable only via its container's own
                # dispatch, and a repeat_until body only via its loop router.
                if target_container is not None and target_container is not node_container:
                    continue
                graph.add_edge(str(node.id), str(edge.target_node_id))
                wired_any = True

            if not wired_any:
                if node_container is not None:
                    # A repeat_until body node that leads nowhere would wire the
                    # *whole run* to END from inside the loop. The tail node owes
                    # the loop its back-edge; anything else is an unfinished
                    # graph, refused here rather than silently ending the run.
                    raise UnsupportedLoopBody(
                        f"repeat_until {node_container.label!r}: body node {node.label!r} has no outgoing edge — "
                        "every path through a repeat_until body must lead on to another body node or back to the "
                        "repeat_until via a loop_body edge."
                    )
                graph.add_edge(str(node.id), END)

        # for_each nodes — Send-based fan-out, wired last so every
        # body/top-level node above is already registered.
        for for_each in for_each_nodes:
            # A for_each may have `default` outgoing edge(s) to a post-loop
            # continuation node — the "loop, accumulate, then a final answer
            # using the accumulation" pattern. The continuation runs once, after
            # every iteration of every stage completes, reading the loop's
            # accumulated `node_outputs` (Incremental Variables, LoopAccumulators)
            # straight from state. Only `default` is meaningful here — a
            # for_each has no success/failure/condition of its own to branch on.
            fe_outgoing = edges_by_source.get(for_each.id, [])
            fe_by_type = defaultdict(list)
            for edge in fe_outgoing:
                fe_by_type[edge.edge_type].append(edge)
            if set(fe_by_type) - {WorkflowEdge.EdgeType.DEFAULT}:
                raise UnsupportedEdgeType(
                    f"for_each {for_each.label!r} has a non-default outgoing edge — a for_each's only outgoing "
                    "routing is the Send-based loop dispatch plus an optional default post-loop continuation."
                )
            continuation_targets = [str(e.target_node_id) for e in fe_by_type.get(WorkflowEdge.EdgeType.DEFAULT, [])]

            body_nodes = body_nodes_by_for_each.get(for_each.id, [])
            # Four stages — see _for_each_stage_dispatch's
            # own docstring for why json_extraction must run before
            # everything else and execute_query after that; Stage C
            # (Incremental Variable) runs last of all since it may depend on
            # a Stage A *or* Stage B sibling's own now-complete history.
            stage_0_ids = [str(n.id) for n in body_nodes if n.node_type == WorkflowNode.NodeType.JSON_EXTRACTION]
            stage_a_ids = [
                str(n.id) for n in body_nodes
                if n.node_type not in (WorkflowNode.NodeType.JSON_EXTRACTION, WorkflowNode.NodeType.EXECUTE_QUERY)
                and not _is_incremental_custom_input(n)
            ]
            stage_b_ids = [str(n.id) for n in body_nodes if n.node_type == WorkflowNode.NodeType.EXECUTE_QUERY]
            stage_c_ids = [str(n.id) for n in body_nodes if _is_incremental_custom_input(n)]

            source_node = _loop_items_source_node(for_each, nodes_by_id, edges)
            source_label = source_node.label if source_node is not None else None
            items_key = ((for_each.config or {}).get("loop_items") or {}).get("key")

            stage_a_barrier_id = f"__for_each_{for_each.id}_stage_a"
            stage_b_barrier_id = f"__for_each_{for_each.id}_stage_b"
            stage_c_barrier_id = f"__for_each_{for_each.id}_stage_c"
            # The loop-done barrier converges *after* every iteration of every
            # stage — the single point where the whole loop's accumulated
            # output exists — and flows to the post-loop continuation (or END).
            loop_done_id = f"__for_each_{for_each.id}_done"
            graph.add_node(stage_a_barrier_id, _stage_barrier_noop)
            graph.add_node(stage_b_barrier_id, _stage_barrier_noop)
            graph.add_node(stage_c_barrier_id, _stage_barrier_noop)
            graph.add_node(loop_done_id, _stage_barrier_noop)
            for node_id in stage_0_ids:
                graph.add_edge(node_id, stage_a_barrier_id)
            for node_id in stage_a_ids:
                graph.add_edge(node_id, stage_b_barrier_id)
            for node_id in stage_b_ids:
                graph.add_edge(node_id, stage_c_barrier_id)
            for node_id in stage_c_ids:
                graph.add_edge(node_id, loop_done_id)
            if continuation_targets:
                for target in continuation_targets:
                    graph.add_edge(loop_done_id, target)
            else:
                graph.add_edge(loop_done_id, END)

            graph.add_conditional_edges(stage_c_barrier_id, _for_each_final_stage_dispatch(stage_c_ids, loop_done_id))
            graph.add_conditional_edges(
                stage_b_barrier_id,
                _for_each_stage_dispatch(for_each, stage_b_ids, stage_c_barrier_id, source_label, items_key, self.assistant_message),
            )
            graph.add_conditional_edges(
                stage_a_barrier_id,
                _for_each_stage_dispatch(for_each, stage_a_ids, stage_b_barrier_id, source_label, items_key, self.assistant_message),
            )
            graph.add_conditional_edges(
                str(for_each.id),
                _for_each_stage_dispatch(
                    for_each, stage_0_ids, stage_a_barrier_id, source_label, items_key, self.assistant_message,
                    on_empty_id=loop_done_id,
                ),
            )

        # if_condition nodes — condition routing, wired last for
        # the same reason as for_each above. A static edge into the child,
        # then the real condition_true/condition_false decision attached to
        # the *child's* own outgoing routing (the real response_value this
        # needs only exists once the child has run) — never to the
        # if_condition node itself, which only ever has the one static edge.
        for if_condition in if_condition_nodes:
            outgoing = edges_by_source.get(if_condition.id, [])
            by_type = defaultdict(list)
            for edge in outgoing:
                by_type[edge.edge_type].append(edge)
            if set(by_type) - {WorkflowEdge.EdgeType.CONDITION_TRUE, WorkflowEdge.EdgeType.CONDITION_FALSE}:
                raise UnsupportedEdgeType(
                    f"if_condition {if_condition.label!r} has an edge type other than "
                    "condition_true/condition_false — not supported."
                )
            children = children_by_if_condition.get(if_condition.id, [])
            if not children:
                raise UnsupportedEdgeType(f"if_condition {if_condition.label!r} has no child to evaluate.")
            child = children[0]
            true_edges = by_type.get(WorkflowEdge.EdgeType.CONDITION_TRUE, [])
            false_edges = by_type.get(WorkflowEdge.EdgeType.CONDITION_FALSE, [])
            true_target = str(true_edges[0].target_node_id) if true_edges else None
            false_target = str(false_edges[0].target_node_id) if false_edges else None

            graph.add_edge(str(if_condition.id), str(child.id))
            graph.add_conditional_edges(
                str(child.id),
                _if_condition_router(child.label, (if_condition.config or {}).get("success_condition") or {}, true_target, false_target),
            )

        # repeat_until nodes — the loop router. Wired last, like
        # for_each/if_condition above, so every body node it routes into is
        # already registered. The compiled shape:
        #
        #   upstream ─default→ repeat_until ─(router, not met)→ incr ─→ bodyEntry
        #                                   └─(router, met)────→ exitTarget (or END)
        #   lastBody ─loop_body→ repeat_until        (the back-edge, wired above)
        #
        # Every structural requirement is checked here, at compile time —
        # never guessed at run time, the same posture if_condition takes.
        for repeat_until in repeat_until_nodes:
            body_nodes = body_nodes_by_repeat_until.get(repeat_until.id, [])
            if not body_nodes:
                raise UnsupportedLoopBody(f"repeat_until {repeat_until.label!r} has an empty body — nothing to repeat.")

            outgoing = edges_by_source.get(repeat_until.id, [])
            ru_by_type = defaultdict(list)
            for edge in outgoing:
                ru_by_type[edge.edge_type].append(edge)
            if set(ru_by_type) - {WorkflowEdge.EdgeType.DEFAULT}:
                raise UnsupportedEdgeType(
                    f"repeat_until {repeat_until.label!r} has a non-default outgoing edge — its only outgoing "
                    "routing is the loop router (into the body, or out to the continuation)."
                )
            # Body entry vs. loop exit is told apart by containment, exactly as
            # planned: an outgoing edge landing *inside* this repeat_until is
            # the entry, one landing outside it is the post-loop continuation.
            entry_edges, exit_edges = [], []
            for edge in ru_by_type.get(WorkflowEdge.EdgeType.DEFAULT, []):
                target_container = enclosing_container.get(edge.target_node_id)
                (entry_edges if target_container is repeat_until else exit_edges).append(edge)
            if len(entry_edges) != 1:
                raise UnsupportedLoopBody(
                    f"repeat_until {repeat_until.label!r} needs exactly one edge into its body (its entry node) — "
                    f"found {len(entry_edges)}."
                )
            if len(exit_edges) > 1:
                raise UnsupportedEdgeType(
                    f"repeat_until {repeat_until.label!r} has more than one exit edge — a loop leaves to a single "
                    "continuation node."
                )
            exit_target = str(exit_edges[0].target_node_id) if exit_edges else None

            # The back-edge names the node the condition is evaluated against —
            # "run the body; check the tail answer; met → exit, else → repeat."
            back_edges = [
                e for e in edges
                if e.edge_type == WorkflowEdge.EdgeType.LOOP_BODY and e.target_node_id == repeat_until.id
            ]
            if len(back_edges) != 1:
                raise UnsupportedLoopBody(
                    f"repeat_until {repeat_until.label!r} needs exactly one loop_body back-edge, from its last body "
                    f"node back to itself — found {len(back_edges)}."
                )
            evaluated_node = nodes_by_id.get(back_edges[0].source_node_id)
            if evaluated_node is None or enclosing_container.get(evaluated_node.id) is not repeat_until:
                raise UnsupportedLoopBody(
                    f"repeat_until {repeat_until.label!r}'s loop_body back-edge must start at one of its own body "
                    "nodes."
                )
            if evaluated_node.node_type != WorkflowNode.NodeType.GET_ANSWER:
                # Same restriction, for the same reason, as if_condition's
                # single evaluable child: a `get_answer`'s `response_value` is
                # the only thing this engine can evaluate a condition against.
                raise UnsupportedLoopBody(
                    f"repeat_until {repeat_until.label!r}: its loop_body back-edge starts at a "
                    f"{evaluated_node.node_type!r} node ({evaluated_node.label!r}) — the condition can only be "
                    "evaluated against a Get Answer's response_value."
                )

            config = repeat_until.config or {}
            max_iterations = config.get("max_iterations")
            # Mandatory, with no default — §7's guardrail is that a loop can
            # never be unbounded, so a missing/invalid cap is a compile error,
            # not a fallback number this compiler invents.
            if not isinstance(max_iterations, int) or isinstance(max_iterations, bool) or max_iterations < 1:
                raise UnsupportedLoopBody(
                    f"repeat_until {repeat_until.label!r} needs a max_iterations of at least 1 — a loop is never "
                    f"unbounded (got {max_iterations!r})."
                )

            repeat_key = _repeat_count_key(repeat_until)
            incr_id = f"__repeat_until_{repeat_until.id}_incr"
            graph.add_node(incr_id, _repeat_increment_node(repeat_key))
            graph.add_edge(incr_id, str(entry_edges[0].target_node_id))
            graph.add_conditional_edges(
                str(repeat_until.id),
                _repeat_until_router(
                    evaluated_node.label,
                    config.get("repeat_condition") or {},
                    max_iterations,
                    repeat_key,
                    incr_id,
                    exit_target,
                ),
            )

        # LangGraph counts every node execution against its own recursion limit
        # (default 25), which a real cycle blows through long before
        # `max_iterations` would. Raised to comfortably clear every loop's own
        # worst case, so the thing that stops a loop is always this engine's
        # explicit cap (a `RepeatUntilExceededCap` failure), never LangGraph's
        # generic limit surfacing as an opaque GraphRecursionError.
        self.recursion_limit = _DEFAULT_RECURSION_LIMIT + sum(
            ((ru.config or {}).get("max_iterations") or 0) * (len(body_nodes_by_repeat_until.get(ru.id, [])) + _REPEAT_STEPS_PER_ITERATION)
            for ru in repeat_until_nodes
        )

        return graph


# Whether `PostgresSaver.setup()` has already run in *this* process, keyed by
# the target DB name (so a test process that recreates its DB under the same
# name still re-runs setup if the name were ever reused for a fresh DB — keyed
# defensively rather than a bare bool). `.setup()` issues `CREATE TABLE IF NOT
# EXISTS` DDL on the shared checkpoint tables; calling it on *every* run made
# concurrent runs (a ForEach fan-out, or several chat sessions at once)
# serialize on Postgres catalog locks for no benefit — the tables only ever
# need creating once per process. Guarded here rather than at deploy time so
# there's still no separate migration/bootstrap step to remember.
_CHECKPOINT_TABLES_READY: set[str] = set()


@contextmanager
def _postgres_checkpointer():
    """A real Postgres-backed checkpointer, same database this project
    already runs everything else against — the LangGraph checkpoint tables
    live alongside the product data, not in a new datastore. `.setup()`
    (idempotent DDL) runs once per process per target DB — see
    `_CHECKPOINT_TABLES_READY` — not once per run, to avoid needless
    concurrent-DDL lock contention."""
    db = settings.DATABASES["default"]
    conn_string = f"postgresql://{db['USER']}:{db['PASSWORD']}@{db['HOST']}:{db['PORT']}/{db['NAME']}"
    with PostgresSaver.from_conn_string(conn_string) as checkpointer:
        if db["NAME"] not in _CHECKPOINT_TABLES_READY:
            checkpointer.setup()
            _CHECKPOINT_TABLES_READY.add(db["NAME"])
        yield checkpointer


def run_workflow(workflow, session, message_id, node_executors=None, assistant_message=None, stream_final_node_id=None):
    """Compile, invoke, checkpoint, and produce real `WorkflowRun`/
    `WorkflowNodeRun` rows. Synchronous (`.invoke()`, not `.stream()`) —
    live progress reaches the browser through the realtime events `_emit`
    publishes, not through streamed graph execution.

    `assistant_message`, when passed, is threaded to
    `WorkflowCompiler` for live per-node `current_step` narration — see
    `chat_reply.run_workflow_for_message` for the real chat-reply
    entry point that actually passes one.

    A run may **pause** rather than complete — a
    `project_intervention` node's `interrupt()` checkpoints the state and
    hands back control. `run.status` is then `PAUSED` (not `COMPLETED`); the
    caller checks `run.status` before finalizing a chat reply, and
    `resume_workflow(run, ...)` continues it once a human responds."""
    from apps.agents_workspace.models import AgentChatMessage

    # Link the triggering message when it's a real one — direct/test callers
    # may pass a synthetic message_id that has no row (the FK stays null then,
    # only the in-state `trigger.message_id` carries it).
    real_message_id = message_id if AgentChatMessage.objects.filter(pk=message_id).exists() else None
    run = WorkflowRun.objects.create(workflow=workflow, session=session, message_id=real_message_id)
    initial_state: AgentRunState = {
        "node_outputs": {},
        "trigger": {"session_id": session.id, "message_id": message_id},
        "loop_stack": [],
        "repeat_counts": {},
        "run_id": run.id,
    }
    _emit(run, {"type": "run_started"})
    return _drive(run, workflow, initial_state, node_executors, assistant_message, stream_final_node_id)


def resume_workflow(run, resume_value, node_executors=None, assistant_message=None, stream_final_node_id=None):
    """Continues a `paused` run once a reviewer has answered its
    `project_intervention`. Recompiles the *same* workflow
    (the checkpoint holds the paused state under `run.langgraph_thread_id`)
    and invokes `Command(resume=resume_value)` — the paused `interrupt()`
    returns `resume_value`, and the run continues to completion (or the next
    pause). Recompiling per resume is the same "compile once per run"
    posture `WorkflowCompiler` already takes — a workflow edited between
    pause and resume is §11's known migration-mid-run case, unchanged.

    `stream_final_node_id` is re-supplied on resume too — a run that
    pauses (e.g. an ask_user) before its final Get Answer still streams that
    reply once resumed."""
    run.status = WorkflowRun.Status.RUNNING
    run.save(update_fields=["status"])
    return _drive(run, run.workflow, Command(resume=resume_value), node_executors, assistant_message, stream_final_node_id)


def _drive(run, workflow, invoke_input, node_executors, assistant_message, stream_final_node_id=None):
    """Shared compile → invoke → status/emit body for both a fresh run and a
    resume — the only difference is `invoke_input` (initial state vs.
    `Command(resume=...)`). Detects an `interrupt()` pause (`__interrupt__`
    in the result) and leaves the run `PAUSED`, emitting `interrupt_requested`
    with the interrupt's own payload, instead of marking it completed."""
    compiler = WorkflowCompiler(
        workflow, node_executors=node_executors, assistant_message=assistant_message,
        stream_final_node_id=stream_final_node_id,
    )
    try:
        with _postgres_checkpointer() as checkpointer:
            graph = compiler.build(run).compile(checkpointer=checkpointer)
            config = {
                "configurable": {"thread_id": run.langgraph_thread_id},
                "recursion_limit": compiler.recursion_limit,
            }
            final_state = graph.invoke(invoke_input, config=config)
    except Exception as exc:
        run.status = WorkflowRun.Status.FAILED
        run.finished_at = timezone.now()
        run.save(update_fields=["status", "finished_at"])
        _emit(run, {"type": "run_failed", "error": str(exc)})
        raise

    interrupts = final_state.get("__interrupt__") if isinstance(final_state, dict) else None
    if interrupts:
        run.status = WorkflowRun.Status.PAUSED
        run.save(update_fields=["status"])
        _emit(run, {"type": "interrupt_requested", "interrupts": [i.value for i in interrupts]})
        return run, final_state

    run.status = WorkflowRun.Status.COMPLETED
    run.finished_at = timezone.now()
    run.save(update_fields=["status", "finished_at"])
    _emit(run, {"type": "run_completed"})
    return run, final_state
