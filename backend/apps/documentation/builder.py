"""Builder (spec §3/§6): Document + sections -> DocSnapshot.content (JSON).

``resolve_content`` produces the single source of truth — the fully resolved,
JSON-serialisable document. ``build_snapshot`` persists it as an immutable,
versioned ``DocSnapshot`` and points ``Document.current_snapshot`` at it. Live
preview calls ``resolve_content`` without persisting.
"""

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from .collectors import CollectorContext, collect_block
from .labels import default_title, labels_for
from .models import BlockType, DocSnapshot, Document
from .renderers.html import render_document_html

# Blocks excluded from the auto-generated table of contents.
_TOC_EXCLUDED = {BlockType.COVER, BlockType.TOC, BlockType.PAGE_BREAK}


def _theme_dict(theme):
    return {
        "code": theme.code,
        "name": theme.name,
        "primary_color": theme.primary_color,
        "accent_color": theme.accent_color,
        "text_color": theme.text_color,
        "font_family_headings": theme.font_family_headings,
        "font_family_body": theme.font_family_body,
        "cover_style": theme.cover_style,
        "page_format": theme.page_format,
    }


def resolve_content(document: Document) -> dict:
    """Resolve every included section to JSON. No persistence, no side effects."""
    ctx = CollectorContext(document)
    sections = document.sections.filter(is_included=True, parent_section__isnull=True).order_by(
        "ordinal_position", "id"
    )

    blocks = []
    for section in sections:
        payload = collect_block(section, ctx)
        blocks.append(
            {
                "id": section.id,
                "block_type": section.block_type,
                # A title the user typed wins; a blank one falls back to the
                # block's default *in the document's language* — which is what
                # makes a built-in template's sections follow the selector.
                "title": section.title or default_title(section.block_type, document.language),
                "anchor": f"section-{section.id}",
                "status": payload["status"],
                "data": payload["data"],
                "body_markdown": section.body_markdown,
                "notes": payload["notes"],
            }
        )

    # TOC needs its siblings — fill it once every title/anchor is known.
    toc_entries = [
        {"title": block["title"], "anchor": block["anchor"]}
        for block in blocks
        if block["block_type"] not in _TOC_EXCLUDED
    ]
    for block in blocks:
        if block["block_type"] == BlockType.TOC:
            block["data"] = {"entries": toc_entries}

    return {
        "document": {
            "title": document.title,
            "subtitle": document.subtitle,
            "audience": document.get_audience_display(),
            "language": document.language,
            "generated_at": timezone.now().isoformat(),
        },
        "theme": _theme_dict(document.theme),
        # Frozen into the content, not looked up at render time: a DocSnapshot is
        # immutable, so re-rendering an old snapshot must reproduce it exactly —
        # including its wording — even after the document's language is switched
        # or a label is reworded in `labels.py`.
        "labels": labels_for(document.language),
        "blocks": blocks,
        "build_notes": ctx.notes,
    }


def resolve_html(document: Document) -> str:
    """Live preview: resolve + render, without persisting a snapshot."""
    return render_document_html(resolve_content(document))


@transaction.atomic
def build_snapshot(document: Document, user=None) -> DocSnapshot:
    """Resolve, render, and persist a new immutable snapshot; point the document
    at it and mark it built."""
    content = resolve_content(document)
    html = render_document_html(content)

    last_version = document.snapshots.aggregate(m=Max("version"))["m"] or 0
    snapshot = DocSnapshot.objects.create(
        document=document,
        version=last_version + 1,
        content=content,
        html=html,
        title=document.title,
        subtitle=document.subtitle,
        theme_code=document.theme.code,
        built_by=user,
    )
    document.current_snapshot = snapshot
    document.status = Document.Status.BUILT
    document.save(update_fields=["current_snapshot", "status", "updated_at"])
    return snapshot
