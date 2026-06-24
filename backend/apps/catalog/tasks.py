from celery import shared_task
from django.contrib.auth import get_user_model
from django.db.models import Q

from apps.datasources.models import DataSource

from .introspection import introspect_datasource as _introspect_datasource
from .models import DsColumn, DsTable
from .narration import narrate_datasource as _narrate_datasource
from .narration import narrate_table as _narrate_table
from .narration import narrate_table_columns as _narrate_table_columns
from .profiling import profile_table as _profile_table
from .relationship_interpreter import interpret_relations as _interpret_relations


def _resolve_user(user_id):
    if user_id is None:
        return None
    return get_user_model().objects.filter(pk=user_id).first()


@shared_task
def introspect_datasource(datasource_id, tables=None):
    datasource = DataSource.objects.select_related("db_type").get(pk=datasource_id)
    _introspect_datasource(datasource, tables=tables)

    # Relationship Interpreter runs automatically right after relation
    # detection — no standalone trigger/button (CATALOG_APP.md,
    # DATASOURCE_DOC_AGENTS.md §2).
    introspected = DsTable.objects.filter(datasource_id=datasource_id)
    if tables is not None:
        table_filter = Q()
        for schema_name, table_name in tables:
            table_filter |= Q(schema_name=schema_name, table_name=table_name)
        introspected = introspected.filter(table_filter) if tables else introspected.none()
    for table_id in introspected.values_list("id", flat=True):
        interpret_relations.delay(table_id)


@shared_task
def profile_table(table_id):
    ds_table = DsTable.objects.select_related("datasource__db_type").get(pk=table_id)
    _profile_table(ds_table)


@shared_task
def narrate_datasource(datasource_id, provider=None, triggered_by_id=None):
    datasource = DataSource.objects.select_related("project", "db_type").get(pk=datasource_id)
    _narrate_datasource(datasource, provider=provider, triggered_by=_resolve_user(triggered_by_id))


@shared_task
def narrate_table(table_id, provider=None, triggered_by_id=None):
    ds_table = DsTable.objects.select_related("datasource__project").prefetch_related("columns").get(pk=table_id)
    _narrate_table(ds_table, provider=provider, triggered_by=_resolve_user(triggered_by_id))


@shared_task
def narrate_table_columns(table_id, column_ids=None, provider=None, triggered_by_id=None):
    ds_table = DsTable.objects.select_related("datasource__project").prefetch_related("columns").get(pk=table_id)
    _narrate_table_columns(ds_table, column_ids=column_ids, provider=provider, triggered_by=_resolve_user(triggered_by_id))


@shared_task
def narrate_column(column_id, provider=None, triggered_by_id=None):
    ds_table_id = DsColumn.objects.select_related("ds_table").get(pk=column_id).ds_table_id
    narrate_table_columns(ds_table_id, column_ids=[column_id], provider=provider, triggered_by_id=triggered_by_id)


@shared_task
def interpret_relations(table_id, provider=None, triggered_by_id=None, force=False):
    ds_table = DsTable.objects.select_related("datasource__project").get(pk=table_id)
    _interpret_relations(ds_table, provider=provider, triggered_by=_resolve_user(triggered_by_id), force=force)


@shared_task
def run_quality_checks(datasource_id, triggered_by_id=None):
    """Every enabled quality rule and checkable orphan check of a datasource
    (`quality_checks.run_datasource_checks`)."""
    from .quality_checks import run_datasource_checks

    datasource = DataSource.objects.select_related("project", "db_type").get(pk=datasource_id)
    return run_datasource_checks(datasource, user=_resolve_user(triggered_by_id))
