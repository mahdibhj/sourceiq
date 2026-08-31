"""The planner (AUTONOMOUS_AGENT.md) — a single `generate_structured` call that turns an objective into a
validated, structured plan. **Structured output, not native tool-calling**
(a deliberate design choice): no change to `llm/client.py`.

The plan is validated *before* anything is rendered: every step's `tool` must be
granted and every `expected_output_kind` must be a real `TypedNodeOutput` kind —
a plan can never produce a node the engine would reject. Invalid → `PlanError`
(never a half-built graph).

Scope (N1 v1): a **linear** plan — an ordered list of steps. Branches/loops are
out of scope (a documented deferral, mirrored by the tool registry excluding the
control-flow containers).
"""

from apps.llm.client import generate_structured
from apps.llm.models import LLMCallLog

from . import tools


class PlanError(Exception):
    """A caught, expected planning failure (no tools granted, or a plan that
    references an ungranted tool / unknown output kind) — surfaced to the caller
    as a 400, never a crash and never a half-valid graph."""


def _tool_menu(granted):
    lines = []
    for slug, spec in granted.items():
        args = ", ".join(f"{k} ({v})" for k, v in spec.args_schema.items()) or "no args"
        lines.append(f"- {slug}: {spec.description}\n    args: {args}\n    output_kind: {spec.output_kind}")
    return "\n".join(lines)


_PLAN_INSTRUCTIONS = (
    "You are an agent planner. Given an OBJECTIVE, a compact CATALOG summary, and a menu of TOOLS, "
    "produce a linear plan: an ordered list of steps that, run in sequence, achieves the objective. "
    "Use ONLY tools from the menu. Each step names a tool, the arguments for it, the kind of output it "
    "produces, and why it's needed. Return ONLY JSON of this exact shape:\n"
    "{\n"
    '  "reasoning": "short overall reasoning",\n'
    '  "steps": [\n'
    '    {"intent": "...", "tool": "<slug from the menu>", "args": {...}, '
    '"expected_output_kind": "<the tool\'s output_kind>", "why": "..."}\n'
    "  ],\n"
    '  "unknowns": ["what you are unsure about that could change this plan"],\n'
    '  "confidence": 0.0\n'
    "}"
)


def build_prompt(objective, perception, granted):
    return (
        f"{_PLAN_INSTRUCTIONS}\n\n"
        f"OBJECTIVE:\n{objective.strip()}\n\n"
        f"CATALOG SUMMARY:\n{perception or '(none)'}\n\n"
        f"TOOLS:\n{_tool_menu(granted)}"
    )


def plan(*, objective, perception, granted_tools, project, triggered_by=None):
    """Produce a validated plan for `objective`. Raises `PlanError` on an empty
    grant or an invalid plan; lets `LLMError` propagate (the caller maps it to a
    502, same as the other LLM-backed endpoints)."""
    objective = (objective or "").strip()
    if not objective:
        raise PlanError("An objective is required to plan.")
    grantset = tools.granted(granted_tools)
    if not grantset:
        raise PlanError("No tools are granted to plan with.")

    result = generate_structured(
        project=project,
        task_name="agent_plan",
        prompt=build_prompt(objective, perception, grantset),
        scope_type=LLMCallLog.ScopeType.AGENT_PLAN,
        triggered_by=triggered_by,
    )
    return _validate(result, grantset)


def _validate(result, grantset):
    if not isinstance(result, dict):
        raise PlanError("The planner returned a non-object result.")
    steps = result.get("steps")
    if not isinstance(steps, list) or not steps:
        raise PlanError("The plan has no steps.")

    norm_steps = []
    for i, step in enumerate(steps):
        if not isinstance(step, dict):
            raise PlanError(f"Step {i} is not an object.")
        tool = step.get("tool")
        if tool not in grantset:
            raise PlanError(f"Step {i} uses tool {tool!r}, which isn't in the granted tools.")
        kind = step.get("expected_output_kind")
        if kind not in tools.TYPED_OUTPUT_KINDS:
            raise PlanError(f"Step {i} declares output kind {kind!r}, which isn't a real node output kind.")
        norm_steps.append(
            {
                "intent": str(step.get("intent") or ""),
                "tool": tool,
                "args": step.get("args") if isinstance(step.get("args"), dict) else {},
                "expected_output_kind": kind,
                "why": str(step.get("why") or ""),
            }
        )

    return {
        "reasoning": str(result.get("reasoning") or ""),
        "steps": norm_steps,
        "unknowns": [str(u) for u in result.get("unknowns") or [] if isinstance(u, str)],
        "confidence": result.get("confidence") if isinstance(result.get("confidence"), (int, float)) else None,
    }
