"""Cycle detection for a workflow graph save. Operates on plain ids, not
model instances, so it can validate a graph a client is proposing before
anything is written to the database.

Every edge counted the same regardless of `edge_type`, with exactly one
exception (see `docs/AGENTS_ENGINE.md`): a `repeat_until`'s
**back-edge** — a `loop_body` edge from a node nested inside a `repeat_until`
back to that same `repeat_until`. That edge is a genuine, intended cycle, and
it is the *only* cycle this project's execution engine can build
(`agents_runtime/compiler.py`'s loop router). Everything else stays rejected:
the safe default is still "no cycles at all," narrowed by exactly the one
shape that now has execution semantics to give it meaning.
"""

REPEAT_UNTIL = "repeat_until"
LOOP_BODY = "loop_body"


def is_descendant_of(node_id, ancestor_id, parent_by_id):
    """Whether `node_id` sits anywhere under `ancestor_id` in the
    `parent_node` nesting chain. Python mirror of the canvas' own
    `isDescendantOf` (`workflow-canvas.tsx`) — keep the two in sync if either
    changes, same posture as `catalog_filter.py`/`catalogFilter.ts`.
    Defensively guards against a malformed parent chain that loops back on
    itself (a save that hasn't been validated yet may propose one)."""
    seen = set()
    current = parent_by_id.get(node_id)
    while current is not None and current not in seen:
        if current == ancestor_id:
            return True
        seen.add(current)
        current = parent_by_id.get(current)
    return False


def repeat_until_back_edges(node_types, parent_by_id, edges):
    """The subset of `edges` that are legitimate `repeat_until` back-edges —
    the cycles a graph is allowed to contain.

    `edges` is an iterable of `(source_id, target_id, edge_type)`. An edge
    qualifies only when all three hold: it's a `loop_body` edge, its target is
    a `repeat_until` node, and its source is nested *inside* that same
    `repeat_until` (its body). A `loop_body` edge that fails any of these is
    not a back-edge and stays subject to ordinary cycle detection — a bogus
    one can never smuggle an uninterpretable cycle past this guard.

    Returned as a set of `(source_id, target_id)` pairs."""
    back_edges = set()
    for source_id, target_id, edge_type in edges:
        if edge_type != LOOP_BODY:
            continue
        if node_types.get(target_id) != REPEAT_UNTIL:
            continue
        if not is_descendant_of(source_id, target_id, parent_by_id):
            continue
        back_edges.add((source_id, target_id))
    return back_edges


def find_workflow_call_cycle(this_workflow_id, proposed_target_ids, existing_call_edges):
    """Cross-workflow cycle detection for `call_agent` (see
    `docs/AGENTS_ENGINE.md`). A `call_agent` node makes one workflow invoke
    another as a sub-workflow; a chain that loops back (A calls B calls A, or A
    calls itself) would recurse forever, so it's rejected at *save* time, not
    only discovered at execution.

    Builds the directed "workflow A calls workflow B" graph from
    `existing_call_edges` (every *other* workflow's already-saved call edges,
    as `(source_workflow_id, target_workflow_id)` pairs) plus the edges this
    save itself introduces (`this_workflow_id` → each id in
    `proposed_target_ids`), then reuses `find_cycle` on workflow ids. Returns a
    cycle (list of workflow ids, repeated node at both ends) or None. A
    self-call is the smallest such cycle."""
    edges = list(existing_call_edges) + [(this_workflow_id, t) for t in proposed_target_ids]
    node_ids = {this_workflow_id}
    for source_id, target_id in edges:
        node_ids.add(source_id)
        node_ids.add(target_id)
    return find_cycle(node_ids, edges)


def find_cycle(node_ids, edge_pairs):
    """Returns a list of node ids describing a cycle (in order, with the
    repeated node at both ends), or None if the graph is a DAG."""
    graph = {node_id: [] for node_id in node_ids}
    for source_id, target_id in edge_pairs:
        graph[source_id].append(target_id)

    WHITE, GRAY, BLACK = 0, 1, 2
    color = {node_id: WHITE for node_id in node_ids}
    path = []

    def visit(node_id):
        color[node_id] = GRAY
        path.append(node_id)
        for neighbor in graph[node_id]:
            if color[neighbor] == GRAY:
                cycle_start = path.index(neighbor)
                return path[cycle_start:] + [neighbor]
            if color[neighbor] == WHITE:
                cycle = visit(neighbor)
                if cycle:
                    return cycle
        path.pop()
        color[node_id] = BLACK
        return None

    for node_id in node_ids:
        if color[node_id] == WHITE:
            cycle = visit(node_id)
            if cycle:
                return cycle
    return None
