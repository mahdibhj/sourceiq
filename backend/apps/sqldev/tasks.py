from celery import shared_task

from apps.datasources.models import DataSource

from .routines import scan_datasource_routines


@shared_task
def scan_routines(datasource_id):
    """Reads a datasource's views, procedures and functions (SQL_DEV.md §18)."""
    datasource = DataSource.objects.select_related("db_type").filter(pk=datasource_id).first()
    if datasource is None:
        return
    scan_datasource_routines(datasource)
