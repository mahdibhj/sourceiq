"""Steps A and B of the pipeline (DATASOURCE_KNOWLEDGE.md): get text out of
whatever the user attached, then slice it into sections.

Everything here is deterministic except image transcription, which needs a
vision call to produce text at all. Nothing here interprets meaning — that's
the Document Analyst (step C).

Like every other task-driven flow in this codebase, a document always ends in a
terminal state (`analyzed`/`failed`), never stuck mid-pipeline, even on a
completely unexpected exception.
"""

import hashlib

from .fetching import FetchFailed, fetch_url
from .models import DocSection, DsDocument
from .parsers import (
    ExtractionFailed,
    extract_excel,
    extract_html,
    extract_pdf,
    extract_plain_text,
    extract_word,
    html_title,
)
from .sectioning import split_into_sections

_FILE_PARSERS = {
    DsDocument.ContentType.WORD: extract_word,
    DsDocument.ContentType.EXCEL: extract_excel,
    DsDocument.ContentType.TEXT: extract_plain_text,
    DsDocument.ContentType.MARKDOWN: extract_plain_text,
}

_EXTENSION_CONTENT_TYPES = {
    "pdf": DsDocument.ContentType.PDF,
    "doc": DsDocument.ContentType.WORD,
    "docx": DsDocument.ContentType.WORD,
    "xls": DsDocument.ContentType.EXCEL,
    "xlsx": DsDocument.ContentType.EXCEL,
    "xlsm": DsDocument.ContentType.EXCEL,
    "csv": DsDocument.ContentType.TEXT,
    "txt": DsDocument.ContentType.TEXT,
    "md": DsDocument.ContentType.MARKDOWN,
    "markdown": DsDocument.ContentType.MARKDOWN,
    "png": DsDocument.ContentType.IMAGE,
    "jpg": DsDocument.ContentType.IMAGE,
    "jpeg": DsDocument.ContentType.IMAGE,
    "webp": DsDocument.ContentType.IMAGE,
    "gif": DsDocument.ContentType.IMAGE,
    "html": DsDocument.ContentType.HTML,
    "htm": DsDocument.ContentType.HTML,
}


def content_type_for_filename(filename):
    """Returns None for an extension we can't parse — the caller turns that
    into a 400 at upload time, which is a much better place to refuse a file
    than three seconds later in a worker."""
    extension = (filename or "").rsplit(".", 1)[-1].lower() if "." in (filename or "") else ""
    return _EXTENSION_CONTENT_TYPES.get(extension)


def compute_hash(text):
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def _extract_text(document, provider=None, triggered_by=None):
    """Returns (text, detected_language)."""
    if document.source_kind == DsDocument.SourceKind.PASTED_TEXT:
        return document.extracted_text, ""

    if document.source_kind == DsDocument.SourceKind.URL:
        try:
            final_url, header_content_type, body = fetch_url(document.url)
        except FetchFailed as exc:
            raise ExtractionFailed(str(exc)) from exc
        if "html" in header_content_type or not header_content_type:
            text = extract_html(body)
            if not document.title or document.title == document.url:
                document.title = html_title(body) or document.title
        else:
            text = body
        document.url = final_url
        return text, ""

    if document.content_type == DsDocument.ContentType.IMAGE:
        from .transcription import transcribe_image

        return transcribe_image(document, provider=provider, triggered_by=triggered_by)

    if document.content_type == DsDocument.ContentType.PDF:
        with document.file.open("rb") as f:
            # page_markers=True so sections can cite an honest "p. 12" rather
            # than "somewhere in this PDF".
            return extract_pdf(f, page_markers=True), ""

    if document.content_type == DsDocument.ContentType.HTML:
        with document.file.open("rb") as f:
            return extract_html(extract_plain_text(f)), ""

    parser = _FILE_PARSERS.get(document.content_type)
    if not parser:
        raise ExtractionFailed(f"No parser for content type {document.content_type!r}.")
    with document.file.open("rb") as f:
        return parser(f), ""


def ingest_document(document, provider=None, triggered_by=None, force=False):
    """Extract + section. Returns the document, always in a terminal-ish state:
    `extracting`->failed, or ready for the analyst to pick up.

    Unchanged content is a no-op (same `content_hash`): re-running ingestion on
    a document nobody has touched shouldn't wipe and rebuild sections whose
    insights are already under review.
    """
    document.analysis_status = DsDocument.AnalysisStatus.EXTRACTING
    document.save(update_fields=["analysis_status", "updated_at"])

    try:
        text, language = _extract_text(document, provider=provider, triggered_by=triggered_by)
        if not (text or "").strip():
            raise ExtractionFailed("No readable text found in this document.")
    except Exception as exc:
        document.extracted_text = ""
        document.extraction_status = DsDocument.ExtractionStatus.FAILED
        document.extraction_error = str(exc)
        document.analysis_status = DsDocument.AnalysisStatus.FAILED
        document.analysis_error = ""
        document.save()
        return document

    new_hash = compute_hash(text)
    unchanged = new_hash == document.content_hash and document.sections.exists()

    document.extracted_text = text
    document.extraction_status = DsDocument.ExtractionStatus.DONE
    document.extraction_error = ""
    document.content_hash = new_hash
    if language:
        document.language = language
    document.save()

    if unchanged and not force:
        return document

    document.sections.all().delete()
    DocSection.objects.bulk_create(
        [
            DocSection(document=document, **section)
            for section in split_into_sections(text, content_type=document.content_type)
        ]
    )
    return document
