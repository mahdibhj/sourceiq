"""Deterministic document text extraction for business documents — no AI here,
just parsing.

The per-format parsing itself lives in `apps.knowledge.parsers`, shared with the
datasource-documentation module (DATASOURCE_KNOWLEDGE.md) so there's one
implementation rather than two that drift apart. What stays here is what's
specific to `DocResource`: which parser a FileType maps to, and the
status/error bookkeeping. See KPI_PROCESSING.md.
"""

from apps.knowledge.parsers import ExtractionFailed, extract_excel, extract_pdf, extract_word

from .models import DocResource

# Re-exported: callers (and tests) that already import ExtractionFailed from
# this module keep working after the parsing move.
__all__ = ["ExtractionFailed", "extract_document_text"]

_EXTRACTORS = {
    DocResource.FileType.WORD: extract_word,
    DocResource.FileType.PDF: extract_pdf,
    DocResource.FileType.EXCEL: extract_excel,
}


def extract_document_text(doc_resource):
    """Always leaves the DocResource in a terminal state (done/failed) — never
    stuck at pending, even on a totally unexpected parsing exception."""
    extractor = _EXTRACTORS[doc_resource.file_type]
    try:
        with doc_resource.file.open("rb") as f:
            text = extractor(f)
        if not text.strip():
            raise ExtractionFailed("No extractable text found in this document.")
        doc_resource.extracted_text = text
        doc_resource.extraction_status = DocResource.ExtractionStatus.DONE
        doc_resource.extraction_error = ""
    except Exception as exc:
        doc_resource.extracted_text = ""
        doc_resource.extraction_status = DocResource.ExtractionStatus.FAILED
        doc_resource.extraction_error = str(exc)

    doc_resource.save(update_fields=["extracted_text", "extraction_status", "extraction_error"])
    return doc_resource
