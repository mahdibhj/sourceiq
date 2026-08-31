"""The `filter_relevant_items` and `chunk_input` nodes — real executors
(rather than the inert `actions._inert_placeholder_node`).

Both read a **referenced upstream output** — the same `(nodeType, label)`
reference model the Prompt Builder already uses — resolve it from the shared
state's `node_outputs`, transform it, and write a typed output under their own
label (never a bare blob — `state.py`'s typed-port discipline).

- `filter_relevant_items` coerces the referenced output to a list and keeps
  only items matching a **deterministic keyword rule** (v1). LLM/semantic
  relevance and catalog-dict filtering are separately-scoped follow-ups —
  flagged, not silently half-done.
- `chunk_input` reads the referenced output as text and slices it into bounded
  chunks (by character size, optional overlap).

Both degrade gracefully to an empty result (never raise) when their source is
missing, dangling, or an unusable shape — the same "empty, not a failure"
posture the for_each dispatch already takes for an unresolved loop_items array.
"""

import json

from apps.agents_studio.models import WorkflowNode

from .state import AgentRunState, ChunkInputOutput, FilterRelevantItemsOutput

_DEFAULT_CHUNK_SIZE = 2000
_MAX_CHUNK_SIZE = 20_000
_MAX_CHUNKS = 500


def _resolve_source_output(state: AgentRunState, config: dict):
    """The upstream output this node reads, by `(nodeType, label)` reference —
    read straight from `node_outputs`, disambiguated by the referenced output's
    own `kind` tag, exactly like `actions._resolve_workflow_input_step`. Returns
    None when unconfigured, dangling, or nested-loop-shaped (a
    `loop_accumulator` — out of scope for the top-level v1)."""
    source = config.get("source") if isinstance(config.get("source"), dict) else {}
    label = source.get("label")
    if not label:
        return None
    output = (state.get("node_outputs") or {}).get(label)
    if not isinstance(output, dict) or output.get("kind") == "loop_accumulator":
        return None
    return output


def _output_to_list(output: dict, items_key: "str | None"):
    """Best-effort coercion of a referenced output to a list of items. Explicit
    per source kind rather than a generic guess: a list-bearing output yields
    its list; a text/JSON output is parsed and its `items_key` (or the whole
    value, if already a list) taken. Anything else → an empty list (graceful)."""
    kind = output.get("kind")
    if kind == "filter_relevant_items":
        return output.get("items") or []
    if kind == "chunk_input":
        return output.get("chunks") or []
    if kind == "get_answer":
        answer = output.get("answer") or {}
        value = answer.get(items_key) if items_key else None
        return value if isinstance(value, list) else []

    # A JSON-text-bearing output (http_tool body, custom_input/document text) —
    # parse it and take a list directly, or the `items_key` of a JSON object.
    raw = output.get("body") if kind == "http_tool" else output.get("text")
    if not isinstance(raw, str) or not raw.strip():
        return []
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        return []
    if isinstance(parsed, list):
        return parsed
    if isinstance(parsed, dict) and items_key and isinstance(parsed.get(items_key), list):
        return parsed[items_key]
    return []


def _output_to_text(output: dict) -> str:
    """Best-effort coercion of a referenced output to a string — a text-bearing
    output yields its text/body directly; a structured one is JSON-encoded."""
    kind = output.get("kind")
    if kind == "http_tool":
        return output.get("body") or ""
    if kind in ("custom_input", "document", "ask_user"):
        return output.get("text") or ""
    if kind in ("filter_relevant_items", "chunk_input"):
        return output.get("text") or ""
    if kind == "get_answer":
        return json.dumps(output.get("answer") or {})
    if kind == "execute_query":
        return json.dumps(output.get("result"))
    if kind == "catalog_data":
        return json.dumps(output.get("data") or {})
    return ""


def _item_matches(item, keywords, match_all: bool, case_sensitive: bool) -> bool:
    """Deterministic keyword match against an item's stringified form — a
    dict/list item is JSON-encoded first so a keyword can hit any nested value.
    No keywords configured → keep everything (a filter with no rule is a
    pass-through, not an empty result)."""
    if not keywords:
        return True
    haystack = item if isinstance(item, str) else json.dumps(item)
    if not case_sensitive:
        haystack = haystack.lower()
        keywords = [k.lower() for k in keywords]
    hits = (kw in haystack for kw in keywords)
    return all(hits) if match_all else any(hits)


def filter_relevant_items_node(state: AgentRunState, node: WorkflowNode) -> dict:
    config = node.config or {}
    label = node.label
    source = config.get("source") if isinstance(config.get("source"), dict) else {}

    output = _resolve_source_output(state, config)
    items = _output_to_list(output, source.get("itemsKey")) if output is not None else []

    keywords = [k for k in (config.get("keywords") or []) if isinstance(k, str) and k.strip()]
    match_all = config.get("match") == "all"
    case_sensitive = bool(config.get("case_sensitive"))
    kept = [it for it in items if _item_matches(it, keywords, match_all, case_sensitive)]

    return {
        "node_outputs": {
            label: FilterRelevantItemsOutput(
                kind="filter_relevant_items", items=kept, text=json.dumps(kept)
            )
        }
    }


def _chunk_text(text: str, size: int, overlap: int) -> list:
    """Slice `text` into <=`size`-char chunks stepping by `size - overlap`,
    bounded to `_MAX_CHUNKS`. `overlap` is clamped below `size` so the step is
    always positive (an overlap >= size would never advance)."""
    if not text:
        return []
    size = max(1, min(_MAX_CHUNK_SIZE, size))
    overlap = max(0, min(overlap, size - 1))
    step = size - overlap
    chunks = []
    for start in range(0, len(text), step):
        chunks.append(text[start : start + size])
        if len(chunks) >= _MAX_CHUNKS:
            break
    return chunks


def chunk_input_node(state: AgentRunState, node: WorkflowNode) -> dict:
    config = node.config or {}
    label = node.label

    output = _resolve_source_output(state, config)
    text = _output_to_text(output) if output is not None else ""

    try:
        size = int(config.get("chunk_size") or _DEFAULT_CHUNK_SIZE)
    except (TypeError, ValueError):
        size = _DEFAULT_CHUNK_SIZE
    try:
        overlap = int(config.get("overlap") or 0)
    except (TypeError, ValueError):
        overlap = 0

    chunks = _chunk_text(text, size, overlap)
    return {
        "node_outputs": {
            label: ChunkInputOutput(kind="chunk_input", chunks=chunks, text=json.dumps(chunks))
        }
    }
