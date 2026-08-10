"""HTML renderer (spec §6).

HTML is the single rendered artifact: it feeds the browser preview and (later)
the WeasyPrint PDF, so what the user sees on screen is the PDF. Django Template
Language, already present — no dependency added.
"""

from django.template.loader import render_to_string

from ..labels import labels_for


def render_document_html(content: dict) -> str:
    # `t` is the frozen label set the builder resolved for this document's
    # language (spec §12.4). Older snapshots predate it, so fall back to
    # resolving from the document's own language, then to English — a snapshot
    # built before this feature must keep rendering.
    labels = content.get("labels") or labels_for(content.get("document", {}).get("language", ""))
    return render_to_string(
        "documentation/document.html",
        {
            "document": content.get("document", {}),
            "theme": content.get("theme", {}),
            "blocks": content.get("blocks", []),
            "build_notes": content.get("build_notes", []),
            "t": labels,
        },
    )
