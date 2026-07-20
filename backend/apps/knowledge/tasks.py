from celery import shared_task
from django.contrib.auth import get_user_model

from .analyst import analyze_document as _analyze_document
from .ingestion import ingest_document as _ingest_document
from .models import DsDocument


def _resolve_user(user_id):
    if user_id is None:
        return None
    return get_user_model().objects.filter(pk=user_id).first()


def _get(document_id):
    return DsDocument.objects.select_related("datasource__project").get(pk=document_id)


@shared_task
def ingest_document(document_id, provider=None, triggered_by_id=None, force=False, then_analyze=True):
    """Extract + section, then chain into analysis. Chained here rather than
    left to the caller so the two halves can't drift apart — a document that
    has been ingested but never analyzed is a state with no UI and no purpose."""
    document = _get(document_id)
    user = _resolve_user(triggered_by_id)
    document = _ingest_document(document, provider=provider, triggered_by=user, force=force)

    if document.extraction_status != DsDocument.ExtractionStatus.DONE:
        return
    if then_analyze:
        analyze_document.delay(document_id, provider=provider, triggered_by_id=triggered_by_id)


@shared_task
def analyze_document(document_id, provider=None, triggered_by_id=None):
    document = _get(document_id)
    _analyze_document(document, provider=provider, triggered_by=_resolve_user(triggered_by_id))
