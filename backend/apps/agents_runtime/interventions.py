"""Human-interruption node functions (`docs/AGENTS_ENGINE.md`) — the point where "draft, never decide" (`AGENT_BUILDER.md`)
stops being only documented intent and becomes *enforced*: a run actually
pauses and waits for a person.

`project_intervention` calls LangGraph's own `interrupt()`, which checkpoints
the whole run state and hands control back — the run is then `paused` until a
reviewer answers via `Command(resume={"decision": ..., "edited_payload": ...})`
(delivered over the WebSocket, `agents_realtime`). On resume the node runs
again from the top, `interrupt()` returns the reviewer's payload, and that
verdict is written into `node_outputs[label]` as an `InterventionOutput`,
referenceable downstream like any other node's output.

`retry_policy` is structurally absent from this node (§6's guardrail) —
retrying a pause that waits for a human is meaningless.
"""

import json

from langgraph.types import interrupt

from apps.agents_studio.models import WorkflowNode
from apps.llm.client import LLMError, generate_structured
from apps.llm.models import LLMCallLog

from .state import AgentRunState, InterventionOutput, UserAnswerOutput


def project_intervention_node(state: AgentRunState, node: WorkflowNode) -> dict:
    """Pauses the run for a project member to approve/reject (and optionally
    edit) a slice of the run's own state before it continues.

    `config.payload_state_key` names which `node_outputs` entry to show the
    reviewer (falls back to the whole `node_outputs` when unset); `config.
    intervention_mode` (`approve_reject` / `approve_reject_edit`) and
    `config.instructions` (free text) travel with the interrupt so the UI
    knows how to render the prompt. The reviewer's response is a dict
    `{"decision": ..., "edited_payload": ...}` — normalized here so a bare
    string resume (a client that just sent "approve") still works."""
    config = node.config or {}
    payload_key = config.get("payload_state_key")
    payload = state["node_outputs"].get(payload_key) if payload_key else state["node_outputs"]

    response = interrupt(
        {
            "node_label": node.label,
            "intervention_mode": config.get("intervention_mode", "approve_reject"),
            "instructions": config.get("instructions", ""),
            "payload": payload,
        }
    )

    if isinstance(response, dict):
        decision = str(response.get("decision", ""))
        edited_payload = response.get("edited_payload")
    else:
        decision = str(response)
        edited_payload = None

    return {
        "node_outputs": {
            node.label: InterventionOutput(kind="project_intervention", decision=decision, edited_payload=edited_payload)
        }
    }


def _resolve_ask_user_choices(state: AgentRunState, node: WorkflowNode) -> "list | None":
    """The stable choice list an `ask_user` shows,
    resolved *before* `interrupt()` so the user always sees a fixed set,
    never one that shifts while they decide:
    - `static` — the list typed in the inspector (`config.choices`).
    - `workflow_input` — a `node_outputs` reference (e.g. table names from a
      `catalog_data`), read from `config.choices_source_label`.
    - `llm_generated` — one extra `generate_structured` call (same client,
      no new LLM integration) asking for `{"choices": [...]}`.
    Returns `None` for `free_text` (no choices at all)."""
    config = node.config or {}
    if config.get("answer_mode") == "free_text":
        return None
    # A choice mode with no explicit `choices_source` defaults to `static` —
    # the Studio's inspector *shows* "static" by default but only writes the
    # key once the dropdown is actually changed, so a node authored with a
    # single/multi choice mode and a typed list (but the dropdown left on its
    # default) arrives here with `choices` set and `choices_source` absent.
    # Treating that as static (rather than "no choices") is what makes those
    # nodes actually surface their list — same "default means default, not
    # empty" robustness posture as everywhere else.
    source = config.get("choices_source") or "static"
    if source == "static":
        choices = config.get("choices")
        return list(choices) if isinstance(choices, list) else []
    if source == "workflow_input":
        output = state["node_outputs"].get(config.get("choices_source_label"))
        value = output.get("answer") if isinstance(output, dict) else None
        return value if isinstance(value, list) else []
    if source == "llm_generated":
        # Deferred import to avoid a cycle (actions -> interventions? no —
        # actions doesn't import interventions; but _build_prompt lives in
        # actions and interventions is imported by compiler, so keep it lazy).
        from .actions import _build_prompt

        question = _build_prompt(node, state)
        from apps.agents_workspace.models import AgentChatSession

        session = AgentChatSession.objects.select_related("project", "created_by").get(pk=state["trigger"]["session_id"])
        try:
            result = generate_structured(
                project=session.project,
                task_name="agents_workspace_ask_user_choices",
                prompt=f"{question}\n\nReturn a JSON object with a 'choices' array of short option strings the user can pick from.",
                scope_type=LLMCallLog.ScopeType.GET_ANSWER,
                scope_id=session.workflow_id,
                triggered_by=session.created_by,
            )
        except LLMError:
            return []
        choices = result.get("choices") if isinstance(result, dict) else None
        return list(choices) if isinstance(choices, list) else []
    return []


def ask_user_node(state: AgentRunState, node: WorkflowNode) -> dict:
    """The `ask_user` node — the agent
    asks the *chat user* a question mid-run and waits, via the same
    `interrupt()` primitive as `project_intervention` (which targets an
    internal reviewer). The question is composed by the same Prompt Builder
    as `get_answer`; `answer_mode` (`free_text`/`single_choice`/
    `multi_choice`) and the resolved-and-frozen `choices` travel with the
    interrupt so the chat UI knows how to render it. The user's reply is
    written to `node_outputs[label]` as a `UserAnswerOutput`, referenceable
    downstream by any Prompt Builder `workflow_input` step exactly like a
    Get Answer's own output."""
    from .actions import _build_prompt

    config = node.config or {}
    question = _build_prompt(node, state)
    choices = _resolve_ask_user_choices(state, node)

    response = interrupt(
        {
            "node_label": node.label,
            "question": question,
            "answer_mode": config.get("answer_mode", "free_text"),
            "choices": choices,
        }
    )

    # Normalize: a dict {"answer": ...}, or a bare value (free text / a choice
    # / a list of choices) sent directly.
    answer = response.get("answer") if isinstance(response, dict) else response
    if isinstance(answer, list):
        text = "\n".join(str(a) for a in answer)
    else:
        text = answer if isinstance(answer, str) else json.dumps(answer)

    return {"node_outputs": {node.label: UserAnswerOutput(kind="ask_user", answer=answer, text=text)}}
