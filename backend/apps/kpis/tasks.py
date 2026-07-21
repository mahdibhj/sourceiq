from celery import shared_task
from django.contrib.auth import get_user_model

from .extraction import extract_document_text as _extract_document_text
from .kpi_extractor import extract_kpis as _extract_kpis
from .models import DocResource


def _resolve_user(user_id):
    if user_id is None:
        return None
    return get_user_model().objects.filter(pk=user_id).first()


@shared_task
def extract_document_text(doc_resource_id):
    doc_resource = DocResource.objects.select_related("project").get(pk=doc_resource_id)
    _extract_document_text(doc_resource)


@shared_task
def extract_kpis(doc_resource_id, provider=None, triggered_by_id=None):
    doc_resource = DocResource.objects.select_related("project").get(pk=doc_resource_id)
    _extract_kpis(doc_resource, provider=provider, triggered_by=_resolve_user(triggered_by_id))
