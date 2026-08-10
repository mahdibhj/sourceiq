"""Structural blocks: cover, toc, rich_text, page_break (spec §3).

``toc`` returns nothing here — the builder fills its entries once every block's
title/anchor is known (a TOC needs its siblings, which a per-block collector
can't see)."""

from .registry import register


@register("cover")
def cover(section, ctx):
    document = ctx.document
    project = ctx.project
    author = ""
    if document.created_by_id:
        author = document.created_by.get_full_name() or document.created_by.get_username()
    return {
        "data": {
            "title": document.title,
            "subtitle": document.subtitle,
            "project_name": project.name,
            "organization": project.organization.name,
            "audience": document.get_audience_display(),
            "author": author,
        }
    }


@register("toc")
def toc(section, ctx):
    # Entries are injected by the builder after all blocks are resolved.
    return {"data": {"entries": []}}


@register("rich_text")
def rich_text(section, ctx):
    # The body lives on the section itself; the renderer reads block.body_markdown.
    return {"data": {"has_body": bool((section.body_markdown or "").strip())}}


@register("page_break")
def page_break(section, ctx):
    return {"data": {}}
