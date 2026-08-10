"""Export rendering (spec §6): always Celery, status polled by the frontend —
the same pattern as DocResource.extraction_status."""

from celery import shared_task
from django.core.files.base import ContentFile
from django.utils import timezone
from django.utils.text import slugify

from .models import DocExport
from .renderers.docx import render_docx
from .renderers.pdf import render_pdf


def _filename(snapshot, extension):
    stem = slugify(snapshot.title or "document") or "document"
    return f"{stem}_v{snapshot.version}.{extension}"


@shared_task
def render_export(export_id):
    export = DocExport.objects.select_related("snapshot__document").get(pk=export_id)
    snapshot = export.snapshot
    try:
        if export.format == DocExport.Format.PDF:
            content = render_pdf(snapshot.html)
            filename = _filename(snapshot, "pdf")
        elif export.format == DocExport.Format.DOCX:
            # From the snapshot's JSON, not its HTML — see renderers/docx.py.
            content = render_docx(snapshot.content)
            filename = _filename(snapshot, "docx")
        elif export.format == DocExport.Format.HTML:
            content = snapshot.html.encode("utf-8")
            filename = _filename(snapshot, "html")
        else:
            raise ValueError(f"Export format '{export.format}' is not supported yet.")

        export.file.save(filename, ContentFile(content), save=False)
        export.file_size = len(content)
        export.status = DocExport.Status.READY
        export.error_message = ""
        export.completed_at = timezone.now()
        export.save(update_fields=["file", "file_size", "status", "error_message", "completed_at"])
    except Exception as exc:  # noqa: BLE001 - a failed export is reported, never silent
        export.status = DocExport.Status.FAILED
        export.error_message = str(exc)[:2000]
        export.completed_at = timezone.now()
        export.save(update_fields=["status", "error_message", "completed_at"])
        raise
