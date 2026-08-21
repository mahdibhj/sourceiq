"""AI-assisted Config (JSON) proposals for Agents Studio ACTIONS nodes — the
inspector's "chat with AI" affordance.
Single-shot only: one prompt in, one JSON config proposal back, nothing
stored server-side (the frontend shows the proposal and only persists it, via
the existing graph-save endpoint, once the human clicks Accept). ACTIONS
node config has no fixed schema yet (AGENT_BUILDER.md — every ACTIONS node
is still an unbuilt placeholder), so this only has to produce *a* plausible
JSON object, not one shaped against a spec that doesn't exist yet."""

import json

from apps.llm.client import generate_structured
from apps.llm.models import LLMCallLog

from .models import WorkflowNode

# Only ACTIONS nodes get the "chat with AI" affordance — TRIGGERS/
# INPUTS-OUTPUTS nodes and the LOOPS containers (for_each/if_condition/group,
# whose config is really just the resizable box's width/height, not a real
# node-type config) are out of scope.
ASSISTABLE_NODE_TYPES = {
    WorkflowNode.NodeType.FILTER_RELEVANT_ITEMS,
    WorkflowNode.NodeType.CHUNK_INPUT,
    WorkflowNode.NodeType.GET_ANSWER,
    WorkflowNode.NodeType.EXECUTE_QUERY,
    WorkflowNode.NodeType.PROJECT_INTERVENTION,
}


def suggest_node_config(*, workflow, node_type, current_config, user_prompt, provider=None, triggered_by=None):
    node_label = WorkflowNode.NodeType(node_type).label

    prompt = f"""You are helping a user draft the JSON configuration for one node of a visual, drag-and-drop AI agent workflow builder (similar to n8n).

Node type: {node_label} ({node_type})
This node type has no fixed config schema yet — it's an early-stage placeholder in the product, not a fully built, executable step. Propose a plausible, reasonable JSON object for what this node's configuration could hold, based on the user's request below. Keep keys short and snake_case. Don't invent unrelated fields or describe an execution engine that doesn't exist.

Current config (a starting point to refine, not something to always preserve as-is — may be empty):
{json.dumps(current_config, indent=2)}

User's request: "{user_prompt}"

Respond with ONLY a JSON object, no markdown code fences, no commentary. The object you return IS the proposed config directly — do not wrap it in a "config" key."""

    return generate_structured(
        project=workflow.project,
        task_name="agents_studio_suggest_node_config",
        prompt=prompt,
        provider=provider,
        scope_type=LLMCallLog.ScopeType.WORKFLOW_NODE,
        scope_id=workflow.id,
        triggered_by=triggered_by,
    )


# "Chat with AI" for Get Answer's "Answer Expected Structure" (separate
# from the generic Config (JSON) affordance above
# — get_answer stays in ASSISTABLE_NODE_TYPES for that generic affordance's
# own view/serializer validation, but the frontend no longer shows that
# button for get_answer specifically; this is its dedicated replacement).
# Deliberately a separate function/prompt, not a reuse of suggest_node_config
# above with `current_config` swapped for the structure — that would still
# frame the request as "draft this node's whole config" to the LLM, which
# would invite unrelated fields (prompt_builder, response_value, filter)
# instead of a pure sample answer shape.
def suggest_answer_structure(*, workflow, current_structure, user_prompt, provider=None, triggered_by=None):
    prompt = f"""You are helping a user draft a sample JSON object representing what shape they expect an AI's answer to take, for a "Get Answer" step in a visual, drag-and-drop AI agent workflow builder (similar to n8n).

This sample JSON is used two ways: shown to the LLM at execution time as "return your final answer matching this exact structure", and its top-level scalar keys (string/number/boolean) can be picked elsewhere in the builder as a single value to check downstream. Every value in the object you return should be a realistic, plausible SAMPLE value of the right type (e.g. a real-looking number or string), not an empty placeholder like "" or 0, unless that genuinely is the most natural example for that field.

Current structure (a starting point to refine, not something to always preserve as-is — may be empty):
{json.dumps(current_structure, indent=2)}

User's request: "{user_prompt}"

Respond with ONLY a JSON object, no markdown code fences, no commentary. The object you return IS the proposed structure directly — do not wrap it in a "structure" key or any other key."""

    return generate_structured(
        project=workflow.project,
        task_name="agents_studio_suggest_answer_structure",
        prompt=prompt,
        provider=provider,
        scope_type=LLMCallLog.ScopeType.WORKFLOW_NODE,
        scope_id=workflow.id,
        triggered_by=triggered_by,
    )
