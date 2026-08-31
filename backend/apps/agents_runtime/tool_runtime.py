"""Autonomous tool execution (AUTONOMOUS_AGENT.md, autonomy level N2).

The chat-coupled node executors (`actions.get_answer_node` etc.) read a session/
message from the run state and cache to `AgentChatMessage*` — an autonomous run
has neither. So a granted `ToolSpec` is executed here directly against the
**charter's** context (project + a datasource), calling the same underlying
primitives with the **same guardrails** (`validate_read_only_select` via
`run_read_only_query`, one `LLMCallLog` per call), never a relaxed path.

v1 executes the two essential reasoning/data tools — `get_answer` (LLM
reasoning) and `execute_query` (read-only SQL). Catalog context is supplied by
PERCEIVE, so `catalog_data` as a tool is redundant here; `http_tool`/`call_agent`
/`filter_relevant_items`/`chunk_input` in autonomous mode are a documented
deferral, raised explicitly rather than silently skipped.
"""

from apps.datasources.connectors import run_read_only_query
from apps.llm.client import LLMError, generate_structured
from apps.llm.models import LLMCallLog

# The tools that have a real autonomous executor in v1 (a subset of the
# registry). A charter may grant more, but only these actually run for now.
AUTONOMOUS_EXECUTABLE_TOOLS = frozenset({"get_answer", "execute_query"})


class ToolNotAutonomousReady(Exception):
    """A granted tool has no autonomous executor yet (v1) — surfaced as the
    action's bounded error, never a silent skip."""


def execute_tool(*, slug, args, project, datasource, run_id, triggered_by=None):
    """Run one granted tool in autonomous mode. Returns a bounded output dict
    `{kind, ..., error}` — a failure is an `error` string, not a raise (so the
    loop can route on it), except an unknown/not-ready tool which raises
    `ToolNotAutonomousReady` (a programming/registry error, caught by the loop)."""
    args = args or {}

    if slug == "get_answer":
        prompt = (args.get("prompt") or "").strip()
        if not prompt:
            return {"kind": "get_answer", "answer": {}, "error": "empty prompt"}
        try:
            answer = generate_structured(
                project=project,
                task_name="agent_autonomous_get_answer",
                prompt=prompt,
                scope_type=LLMCallLog.ScopeType.AGENT_AUTONOMOUS,
                workflow_run_id=run_id,
                triggered_by=triggered_by,
            )
        except LLMError as exc:
            return {"kind": "get_answer", "answer": {}, "error": str(exc)}
        return {"kind": "get_answer", "answer": answer, "error": ""}

    if slug == "execute_query":
        sql = (args.get("sql") or "").strip()
        if not sql:
            return {"kind": "execute_query", "result": None, "error": "empty query"}
        if datasource is None:
            return {"kind": "execute_query", "result": None, "error": "no data source in this charter's scope"}
        try:
            result = run_read_only_query(datasource, sql)  # keeps validate_read_only_select, row cap, timeout
        except Exception as exc:  # UnsafeQueryError or a driver error — bounded, never raised out
            return {"kind": "execute_query", "result": None, "error": str(exc)}
        return {"kind": "execute_query", "result": result, "error": ""}

    raise ToolNotAutonomousReady(f"Tool {slug!r} has no autonomous executor yet.")
