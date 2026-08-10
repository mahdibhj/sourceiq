"""Deterministic SVG diagrams, generated in pure Python (spec §6).

No dependency: an SVG is text, and this module writes it. WeasyPrint renders
inline SVG natively, so the same markup serves the browser preview and the PDF.

Determinism is the point — the same snapshot must always produce the same
picture, or a "what changed between v3 and v4" diff becomes noise. Nothing here
reads a clock or a random source, and every layout is a pure function of the
data plus (for workflows) the positions the user already
arranged on screen.

**Word does not get these.** python-docx cannot embed SVG, and rasterising would
mean adding cairosvg plus its system libraries. The spec's V1 decision stands:
the DOCX renders the same diagram as a textual table (see renderers/docx.py), so
no information is lost — only the picture is.
"""

from __future__ import annotations

from xml.sax.saxutils import escape

# Canvas geometry. Sized for an A4 content column at the document's own margins.
CANVAS_WIDTH = 720
NODE_WIDTH = 150
NODE_HEIGHT = 46
H_GAP = 46
V_GAP = 38
PADDING = 12

# Colours come from the theme's CSS variables where a browser resolves them, with
# a literal fallback for WeasyPrint contexts that don't inherit the page's vars.
NODE_FILL = "#f4f5f7"
STROKE = "#94a3b8"
TEXT = "#1f2937"


def _text_node(x, y, label, *, anchor="middle", size=11, weight="normal"):
    return (
        f'<text x="{x:.0f}" y="{y:.0f}" text-anchor="{anchor}" '
        f'font-family="DejaVu Sans, Helvetica, Arial, sans-serif" font-size="{size}" '
        f'font-weight="{weight}" fill="{TEXT}">{escape(label)}</text>'
    )


def _box(x, y, label, sublabel="", *, fill=NODE_FILL, width=NODE_WIDTH, height=NODE_HEIGHT):
    parts = [
        f'<rect x="{x:.0f}" y="{y:.0f}" width="{width}" height="{height}" rx="6" '
        f'fill="{fill}" stroke="{STROKE}" stroke-width="1"/>',
        _text_node(x + width / 2, y + (18 if sublabel else height / 2 + 4), _truncate(label, 22), weight="bold"),
    ]
    if sublabel:
        parts.append(_text_node(x + width / 2, y + 34, _truncate(sublabel, 26), size=9.5))
    return "".join(parts)


def _orthogonal_edge(x1, y1, x2, y2):
    """An elbow, not a diagonal — an orthogonal edge stays readable when two
    boxes are nearly aligned, which a straight line does not."""
    mid_y = (y1 + y2) / 2
    return (
        f'<path d="M {x1:.0f} {y1:.0f} L {x1:.0f} {mid_y:.0f} L {x2:.0f} {mid_y:.0f} L {x2:.0f} {y2:.0f}" '
        f'fill="none" stroke="{STROKE}" stroke-width="1.2"/>'
    )


def _truncate(value, limit):
    value = str(value or "")
    return value if len(value) <= limit else f"{value[: limit - 1]}…"


def _svg(width, height, body):
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width:.0f} {height:.0f}" '
        f'width="100%" height="auto" role="img">{body}</svg>'
    )


COLUMN_PITCH = NODE_WIDTH + H_GAP
ROW_PITCH = NODE_HEIGHT + V_GAP


def _columns_per_row():
    """How many boxes fit across the canvas at full pitch."""
    return max(1, int((CANVAS_WIDTH - 2 * PADDING + H_GAP) // COLUMN_PITCH))


def _pack_without_overlap(nodes):
    """Lay boxes out from the arrangement the user made, with no two overlapping.

    `nodes` is ``[(key, x, y), …]`` in whatever coordinate space the source
    canvas uses (React Flow's, for the workflow diagrams).
    Returns ``{key: (x, y)}`` in SVG coordinates.

    The user's coordinates are honoured as an **ordering** — which horizontal
    band a box sits in, and its left-to-right rank within that band — not as
    exact positions. Scaling them literally is what used to let boxes cover
    each other: nothing on a free-form canvas guarantees that the six
    dimensions a user spread across 1400px still fit once that width is
    squeezed into an A4 column, and the old code never checked. Six boxes
    150px wide landed 109px apart, each hiding a third of its neighbour.

    Snapping to a pitched grid instead means overlap is impossible by
    construction rather than merely unlikely, and a band holding more boxes
    than fit wraps onto a continuation row instead of overprinting itself.
    Still a pure function of the input — same arrangement, same picture.
    """
    if not nodes:
        return {}

    xs = [x for _, x, _ in nodes]
    ys = [y for _, _, y in nodes]
    span_x = (max(xs) - min(xs)) or 1
    span_y = (max(ys) - min(ys)) or 1

    per_row = _columns_per_row()
    usable_width = (per_row - 1) * COLUMN_PITCH or 1
    # Generous on purpose: boxes the user placed at visibly different heights
    # must land in different bands rather than collapsing into one.
    usable_height = max(1, len(nodes) * ROW_PITCH)

    scaled = [
        (key, (x - min(xs)) / span_x * usable_width, (y - min(ys)) / span_y * usable_height)
        for key, x, y in nodes
    ]
    # Ties broken by x then key, so the output never depends on input order.
    scaled.sort(key=lambda item: (item[2], item[1], str(item[0])))

    positions = {}

    def place_band(band, row):
        """Place one horizontal band; returns the next free row."""
        ordered = sorted(band, key=lambda item: (item[1], str(item[0])))

        if len(ordered) > per_row:
            # Denser than the canvas can honour. Pack it as a full grid in the
            # user's left-to-right order rather than following the x hints into
            # a ragged shape with holes in it — at this density the hints can't
            # be respected anyway, and a tidy block reads better than a
            # half-kept arrangement.
            for index, (key, _, _) in enumerate(ordered):
                offset, column = divmod(index, per_row)
                positions[key] = (
                    PADDING + column * COLUMN_PITCH,
                    PADDING + (row + offset) * ROW_PITCH,
                )
            return row + (len(ordered) + per_row - 1) // per_row

        taken = -1
        for index, (key, x, _) in enumerate(ordered):
            # Keep the user's horizontal position where there's room for it,
            # bounded so the boxes still queued behind this one keep a column,
            # then pushed right so a box can never land on the previous one.
            ceiling = per_row - 1 - (len(ordered) - 1 - index)
            column = max(taken + 1, min(int(round(x / COLUMN_PITCH)), ceiling))
            taken = column
            positions[key] = (PADDING + column * COLUMN_PITCH, PADDING + row * ROW_PITCH)
        return row + 1

    row = 0
    band = []
    band_top = None
    for key, x, y in scaled:
        # A box more than one box-height below the band's first member starts a
        # new band — that's the threshold at which the user meant "lower down",
        # not "alongside".
        if band_top is not None and y - band_top > NODE_HEIGHT:
            row = place_band(band, row)
            band = []
            band_top = None
        if band_top is None:
            band_top = y
        band.append((key, x, y))
    if band:
        place_band(band, row)

    # Centre the whole block, not each row: a diagram that never fills the
    # canvas' full width otherwise hugs the left edge with a lopsided margin,
    # and centring row by row would knock the columns out of alignment.
    # `positions` starts at PADDING, so the block's own width excludes it.
    block_width = max(x for x, _ in positions.values()) + NODE_WIDTH - PADDING
    offset = max(0.0, (CANVAS_WIDTH - block_width) / 2 - PADDING)
    return {key: (x + offset, y) for key, (x, y) in positions.items()}


def _canvas_height(positions):
    return max(y for _, y in positions.values()) + NODE_HEIGHT + PADDING


def _in_reading_order(items, positions):
    """Emit boxes top-to-bottom, left-to-right rather than in the order the
    caller's queryset happened to return them.

    `_pack_without_overlap` already places a box independently of input order,
    but the *markup* would still differ, and a collector reading
    ``workflow.nodes.all()`` has no ordering guarantee from the database. Two
    builds of an unchanged graph would then produce two different SVG strings —
    exactly the version-diff noise this module exists to avoid.
    """
    return sorted(items, key=lambda item: (*positions[item["id"]][::-1], str(item["id"])))


def render_erd(tables: list[dict], relations: list[dict]) -> str:
    """Catalog ERD: one box per table, grouped by datasource, orthogonal edges.

    `tables` are ``{"id", "label", "datasource"}``; `relations` are
    ``{"from_id", "to_id"}``. Ids that don't resolve to a drawn box are skipped
    rather than raising — a scoped block legitimately shows part of the graph.
    """
    if not tables:
        return ""

    positions: dict[int, tuple[float, float]] = {}
    body: list[str] = []
    y = PADDING
    # Grouped by datasource, in the order the caller gave them: a stable input
    # order is what keeps the picture stable between builds.
    for datasource in dict.fromkeys(table["datasource"] for table in tables):
        group = [table for table in tables if table["datasource"] == datasource]
        body.append(_text_node(PADDING, y + 10, datasource, anchor="start", size=11, weight="bold"))
        y += 22
        per_row = _columns_per_row()
        for index, table in enumerate(group):
            row, column = divmod(index, per_row)
            x = PADDING + column * COLUMN_PITCH
            box_y = y + row * ROW_PITCH
            positions[table["id"]] = (x, box_y)
            body.append(_box(x, box_y, table["label"]))
        rows = (len(group) + per_row - 1) // per_row
        y += rows * ROW_PITCH + 10

    edges = []
    for relation in relations:
        source = positions.get(relation["from_id"])
        target = positions.get(relation["to_id"])
        if not source or not target or source == target:
            continue
        edges.append(
            _orthogonal_edge(
                source[0] + NODE_WIDTH / 2, source[1] + NODE_HEIGHT, target[0] + NODE_WIDTH / 2, target[1]
            )
        )

    # Edges first so boxes paint over them.
    return _svg(CANVAS_WIDTH, y, "".join(edges) + "".join(body))


def render_workflow(nodes: list[dict], edges: list[dict]) -> str:
    """Agent workflow graph, reusing `WorkflowNode.position_x/y` — the same
    arrangement the builder sees on the canvas."""
    if not nodes:
        return ""

    positions = _pack_without_overlap([(node["id"], node["x"], node["y"]) for node in nodes])

    drawn_edges = []
    for edge in edges:
        source = positions.get(edge["from_id"])
        target = positions.get(edge["to_id"])
        if not source or not target:
            continue
        drawn_edges.append(
            _orthogonal_edge(
                source[0] + NODE_WIDTH / 2, source[1] + NODE_HEIGHT, target[0] + NODE_WIDTH / 2, target[1]
            )
        )

    boxes = [
        _box(*positions[node["id"]], node["label"], node.get("sublabel", ""))
        for node in _in_reading_order(nodes, positions)
    ]
    return _svg(CANVAS_WIDTH, _canvas_height(positions), "".join(sorted(drawn_edges)) + "".join(boxes))
