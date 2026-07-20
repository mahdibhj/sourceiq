"""Deterministic slicing of an extracted document into DocSection-sized pieces.

Three rules, in priority order (DATASOURCE_KNOWLEDGE.md):

1. A markdown heading starts a new section — documents that have structure keep it.
2. A markdown table is never cut mid-row, and never split without its header
   row repeated. A data dictionary's header row *is* the meaning of every row
   under it; a chunk that loses it is a grid of unlabelled strings.
3. Otherwise, accumulate up to a target size.

No overlap between sections. Overlap is a retrieval-system trick that buys
nothing here: sections aren't matched by similarity search, they're all read.
"""

import re

from .parsers import PAGE_MARKER_PREFIX

TARGET_CHARS = 2000
# Hard ceiling. A single table bigger than this is split into several sections
# (header row repeated), rather than becoming one prompt-busting section.
MAX_CHARS = 4000

_HEADING_RE = re.compile(r"^(#{1,4})\s+(.*)$")
_PAGE_MARKER_RE = re.compile(re.escape(PAGE_MARKER_PREFIX) + r"(\d+)\s*-->")
_SHEET_HEADING_RE = re.compile(r"^##\s+(.+)$")


def _is_table_line(line):
    return line.lstrip().startswith("|")


def _split_table(lines):
    """Split an oversized markdown table into chunks, repeating the header
    row (and its `---` separator) at the top of each one."""
    header = lines[:2] if len(lines) > 2 and set(lines[1].replace("|", "").strip()) <= {"-", " "} else []
    body = lines[len(header) :]
    header_text = "\n".join(header)
    header_len = len(header_text) + 1 if header else 0

    chunks = []
    current = []
    current_len = header_len
    for line in body:
        if current and current_len + len(line) + 1 > MAX_CHARS:
            chunks.append("\n".join(header + current))
            current = []
            current_len = header_len
        current.append(line)
        current_len += len(line) + 1
    if current:
        chunks.append("\n".join(header + current))
    return chunks


def _blocks(text):
    """Yield (kind, content, page) tuples. `kind` is 'heading', 'table' or
    'text'; a table is atomic (never split by this pass), and page tracks the
    most recent PDF page marker so citations can say where they came from."""
    lines = text.split("\n")
    page = None
    buffer = []
    table_buffer = []

    def flush_text():
        if buffer:
            content = "\n".join(buffer).strip()
            buffer.clear()
            if content:
                return ("text", content, page)
        return None

    def flush_table():
        if table_buffer:
            content = "\n".join(table_buffer)
            table_buffer.clear()
            return ("table", content, page)
        return None

    for line in lines:
        marker = _PAGE_MARKER_RE.search(line)
        if marker:
            for item in (flush_table(), flush_text()):
                if item:
                    yield item
            page = int(marker.group(1))
            continue

        if _is_table_line(line):
            item = flush_text()
            if item:
                yield item
            table_buffer.append(line)
            continue

        item = flush_table()
        if item:
            yield item

        heading = _HEADING_RE.match(line.strip())
        if heading:
            item = flush_text()
            if item:
                yield item
            yield ("heading", heading.group(2).strip(), page)
            continue

        if line.strip():
            buffer.append(line)
        else:
            item = flush_text()
            if item:
                yield item

    for item in (flush_table(), flush_text()):
        if item:
            yield item


def _page_ref(page, heading_trail, content_type):
    if page is not None:
        return f"p. {page}"
    if content_type == "excel" and heading_trail:
        return f"sheet {heading_trail}"[:50]
    return ""


def split_into_sections(text, content_type=""):
    """Returns a list of dicts ready to build DocSection rows from:
    {order, heading, page_ref, text, char_count}."""
    sections = []
    current_lines = []
    current_len = 0
    current_heading = ""
    current_page = None

    def flush():
        nonlocal current_lines, current_len
        if not current_lines:
            return
        body = "\n\n".join(current_lines).strip()
        current_lines = []
        current_len = 0
        if not body:
            return
        sections.append(
            {
                "order": len(sections),
                "heading": current_heading[:500],
                "page_ref": _page_ref(current_page, current_heading, content_type),
                "text": body,
                "char_count": len(body),
            }
        )

    for kind, content, page in _blocks(text):
        if kind == "heading":
            flush()
            current_heading = content
            current_page = page
            continue

        # A section never spans two pages. Merging them would be harmless for
        # the text but not for `page_ref`: the citation would claim page 1
        # while quoting page 7, which is worse than having more sections.
        if page != current_page and current_lines:
            flush()
        current_page = page if page is not None else current_page

        pieces = [content]
        if kind == "table" and len(content) > MAX_CHARS:
            pieces = _split_table(content.split("\n"))

        for piece in pieces:
            # A piece that can't fit alongside what's already buffered starts a
            # new section rather than pushing it over the cap.
            if current_lines and current_len + len(piece) > TARGET_CHARS:
                flush()
                current_page = page
            current_lines.append(piece)
            current_len += len(piece)
            if current_len >= TARGET_CHARS:
                flush()
                current_page = page

    flush()
    return sections
