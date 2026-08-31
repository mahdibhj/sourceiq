"""The tool registry (`AUTONOMOUS_AGENT.md`) — a declarative menu of the capabilities a planner may compose.

Each `ToolSpec` re-exposes an *existing* node type (no rewrite): its slug is the
node type, `to_node(args)` turns the planner's arguments into the real
`(node_type, config)` a `WorkflowNode` needs, and `output_kind` is the
`TypedNodeOutput` tag it produces — the same typed-port vocabulary as the rest
of the engine, so a plan can be checked against it *before* a node is created.

**Deny-by-default**: `granted(slugs)` narrows the registry to a whitelist. A
tool absent from the whitelist is never presented to the model — an authority
absence, not a prompt instruction.

Scope (N1 v1): the plannable capabilities are the linear data/action nodes.
`prompt` (the trigger) is added by the renderer, not planned; `ask_user`/
`project_intervention` (human pauses) and the control-flow containers
(`for_each`/`if_condition`/`repeat_until`/`group`) are out of N1 v1 — a plan is
a linear pipeline. Both are documented deferrals, not silent gaps.
"""

from dataclasses import dataclass
from typing import Callable

from apps.agents_studio.models import WorkflowNode

AUTHORITY_READ = "read"
AUTHORITY_WRITE = "write"

# The TypedNodeOutput `kind`s a plan step can target (state.py). Excludes the
# loop accumulator/contribution internal shapes — those aren't a node a plan
# aims at. Kept here as the single source the planner validates against.
TYPED_OUTPUT_KINDS = frozenset(
    {
        "catalog_data",
        "document",
        "custom_input",
        "json_extraction",
        "get_answer",
        "execute_query",
        "http_tool",
        "filter_relevant_items",
        "chunk_input",
    }
)


@dataclass(frozen=True)
class ToolSpec:
    slug: str
    node_type: str
    title: str
    description: str  # written for the model — what it does, when to pick it
    args_schema: dict  # {field: human/model description} — a light schema, not JSON Schema
    output_kind: str
    authority: str
    indicative_cost: str  # "low" | "high" (an LLM/subworkflow call is "high")
    build_config: Callable[[dict], dict]

    def to_node(self, args=None) -> "tuple[str, dict]":
        """(node_type, config) for a `WorkflowNode`, from the planner's args."""
        return self.node_type, self.build_config(args or {})


# --- Config builders: args -> the real node config -------------------------
# Each mirrors the config shape the executor already reads (see actions.py /
# transforms.py / http_tool.py / inputs_outputs.py), so a rendered node runs
# unchanged on the existing engine.


def _catalog_data_config(args):
    groups = args.get("groups")
    return {"catalog_data_groups": groups if isinstance(groups, list) else ["tables"]}


def _document_config(args):
    return {}


def _custom_input_config(args):
    return {"input_type": args.get("input_type") or "manual_entry", "value": args.get("value") or ""}


def _json_extraction_config(args):
    return {"extract_attribute": {"key": args.get("attribute_key") or ""}}


def _get_answer_config(args):
    prompt = (args.get("prompt") or "").strip()
    config = {"prompt_builder": {"steps": [{"type": "manual", "text": prompt}] if prompt else []}}
    structure = args.get("answer_structure")
    if isinstance(structure, dict):
        config["answer_expected_structure"] = structure
    return config


def _execute_query_config(args):
    return {"query_content": {"source": "manual", "text": (args.get("sql") or "").strip()}}


def _filter_relevant_items_config(args):
    # `source` is filled in by the renderer once upstream labels exist; the
    # planner supplies the rule (keywords/match).
    keywords = args.get("keywords")
    return {
        "source": {"nodeType": args.get("source_node_type") or "", "label": args.get("source_label") or ""},
        "keywords": keywords if isinstance(keywords, list) else [],
        "match": args.get("match") if args.get("match") in ("any", "all") else "any",
    }


def _chunk_input_config(args):
    return {
        "source": {"nodeType": args.get("source_node_type") or "", "label": args.get("source_label") or ""},
        "chunk_size": args.get("chunk_size") or 2000,
        "overlap": args.get("overlap") or 0,
    }


def _http_tool_config(args):
    return {
        "url": args.get("url") or "",
        "method": (args.get("method") or "GET").upper(),
        "headers": args.get("headers") if isinstance(args.get("headers"), dict) else {},
        "body": args.get("body") or "",
        "response_path": args.get("response_path") or "",
        "timeout": args.get("timeout") or 10,
    }


def _call_agent_config(args):
    return {"target_workflow_id": args.get("target_workflow_id")}


_SPECS = [
    ToolSpec(
        slug="catalog_data",
        node_type=WorkflowNode.NodeType.CATALOG_DATA,
        title="Catalog data",
        description="Bring the project's catalog (tables, columns, relationships) into the pipeline as context.",
        args_schema={"groups": "list of catalog groups, e.g. ['tables','columns','relationships']"},
        output_kind="catalog_data",
        authority=AUTHORITY_READ,
        indicative_cost="low",
        build_config=_catalog_data_config,
    ),
    ToolSpec(
        slug="document",
        node_type=WorkflowNode.NodeType.DOCUMENT,
        title="Document",
        description="Use the triggering message's own text/attachments as an input.",
        args_schema={},
        output_kind="document",
        authority=AUTHORITY_READ,
        indicative_cost="low",
        build_config=_document_config,
    ),
    ToolSpec(
        slug="custom_input",
        node_type=WorkflowNode.NodeType.CUSTOM_INPUT,
        title="Variable",
        description="A fixed or entered value fed into the pipeline.",
        args_schema={"input_type": "manual_entry | url | prompt_input", "value": "the value (for manual_entry)"},
        output_kind="custom_input",
        authority=AUTHORITY_READ,
        indicative_cost="low",
        build_config=_custom_input_config,
    ),
    ToolSpec(
        slug="json_extraction",
        node_type=WorkflowNode.NodeType.JSON_EXTRACTION,
        title="JSON extraction",
        description="Extract a single attribute from a structured value.",
        args_schema={"attribute_key": "the top-level key to extract"},
        output_kind="json_extraction",
        authority=AUTHORITY_READ,
        indicative_cost="low",
        build_config=_json_extraction_config,
    ),
    ToolSpec(
        slug="filter_relevant_items",
        node_type=WorkflowNode.NodeType.FILTER_RELEVANT_ITEMS,
        title="Filter relevant items",
        description="Keep only the items of an upstream list that match keywords — narrows a large input.",
        args_schema={"keywords": "list of keywords", "match": "any | all"},
        output_kind="filter_relevant_items",
        authority=AUTHORITY_READ,
        indicative_cost="low",
        build_config=_filter_relevant_items_config,
    ),
    ToolSpec(
        slug="chunk_input",
        node_type=WorkflowNode.NodeType.CHUNK_INPUT,
        title="Chunk input",
        description="Split a large text input into bounded chunks.",
        args_schema={"chunk_size": "characters per chunk", "overlap": "overlap in characters"},
        output_kind="chunk_input",
        authority=AUTHORITY_READ,
        indicative_cost="low",
        build_config=_chunk_input_config,
    ),
    ToolSpec(
        slug="get_answer",
        node_type=WorkflowNode.NodeType.GET_ANSWER,
        title="Get answer (LLM)",
        description="Ask the LLM to reason over the assembled inputs and produce a structured answer.",
        args_schema={
            "prompt": "the instruction for the LLM (manual prompt text)",
            "answer_structure": "optional JSON object describing the expected answer shape",
        },
        output_kind="get_answer",
        authority=AUTHORITY_READ,
        indicative_cost="high",
        build_config=_get_answer_config,
    ),
    ToolSpec(
        slug="execute_query",
        node_type=WorkflowNode.NodeType.EXECUTE_QUERY,
        title="Execute query",
        description="Run a read-only SELECT against the data source (same guardrails: read-only, row cap, timeout).",
        args_schema={"sql": "a read-only SELECT statement"},
        output_kind="execute_query",
        authority=AUTHORITY_READ,
        indicative_cost="low",
        build_config=_execute_query_config,
    ),
    ToolSpec(
        slug="http_tool",
        node_type=WorkflowNode.NodeType.HTTP_TOOL,
        title="HTTP tool",
        description="Call an external HTTP API. Can change external state — use with care.",
        args_schema={"url": "the URL", "method": "GET|POST|PUT|PATCH|DELETE", "headers": "object", "body": "string"},
        output_kind="http_tool",
        authority=AUTHORITY_WRITE,
        indicative_cost="low",
        build_config=_http_tool_config,
    ),
    ToolSpec(
        slug="call_agent",
        node_type=WorkflowNode.NodeType.CALL_AGENT,
        title="Call agent",
        description="Invoke another active agent in this project as a sub-workflow.",
        args_schema={"target_workflow_id": "the id of an active workflow in this project"},
        output_kind="get_answer",  # a call_agent binds the sub-workflow's final answer
        authority=AUTHORITY_READ,
        indicative_cost="high",
        build_config=_call_agent_config,
    ),
]

_REGISTRY = {spec.slug: spec for spec in _SPECS}


def registry() -> "dict[str, ToolSpec]":
    """slug -> ToolSpec for every plannable capability."""
    return dict(_REGISTRY)


def granted(slugs) -> "dict[str, ToolSpec]":
    """The registry narrowed to a whitelist — deny by default. An unknown slug
    is ignored (never invented). Passing None grants nothing."""
    if not slugs:
        return {}
    return {slug: _REGISTRY[slug] for slug in slugs if slug in _REGISTRY}


def default_read_only_slugs() -> "list[str]":
    """The safe default whitelist: every READ-authority tool (no HTTP writes)."""
    return [slug for slug, spec in _REGISTRY.items() if spec.authority == AUTHORITY_READ]
