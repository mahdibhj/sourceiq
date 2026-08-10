"""Collector registry (spec §3).

Each block type has a collector: a function ``(section, ctx) -> dict`` that reads
the database and returns a JSON-serialisable payload. Adding a block is adding a
collector + an HTML partial — never touching the builder or the engine.

A block *points* to data via a list of ids in ``section.config``; it never
copies it, and a now-stale id is ignored at build time, never fatal (spec §4).
"""

from __future__ import annotations

# block_type -> collector callable
COLLECTORS = {}


def register(block_type):
    def decorator(fn):
        COLLECTORS[block_type] = fn
        return fn

    return decorator


class CollectorContext:
    """Everything a collector needs, plus a place to record build notes
    (truncation, stale ids) that surface in the snapshot — never a silent drop."""

    def __init__(self, document):
        self.document = document
        self.project = document.project
        self.notes: list[str] = []

    def note(self, message: str) -> None:
        self.notes.append(message)

    def scope(self, section, key):
        """A section's scope is ``config.scope = {datasource_ids, domain_ids}``. Missing/empty means 'everything'."""
        scope = (section.config or {}).get("scope") or {}
        value = scope.get(key)
        return value or []


def collect_block(section, ctx: CollectorContext) -> dict:
    """Resolve one section to its payload. An unregistered block type is not an
    error — it renders as a clean placeholder (the block catalogue is built out
    incrementally)."""
    fn = COLLECTORS.get(section.block_type)
    if fn is None:
        return {"status": "unimplemented", "data": {}, "notes": []}
    result = fn(section, ctx)
    result.setdefault("status", "ok")
    result.setdefault("data", {})
    result.setdefault("notes", [])
    return result
