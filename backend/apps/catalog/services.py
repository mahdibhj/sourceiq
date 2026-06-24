"""Reusable catalog-data helpers shared across views and other apps.

Kept out of `views.py` so `apps.agents_workspace`'s Get Answer
runner can build the exact same DS/Tables/Columns/Relations JSON a Catalog
Data node's "See all data" link shows, without importing view classes or
duplicating the group-to-serializer mapping.
"""

from apps.datasources.serializers import DataSourceSerializer

from .models import DsColumn, DsTable, TableRelation
from .serializers import DsColumnSerializer, DsTableListSerializer, TableRelationSerializer

CATALOG_EXPORT_GROUPS = {"ds", "tables", "columns", "relations"}


def build_catalog_export(datasource, groups):
    """Returns a dict with one key per requested group (`ds`/`tables`/
    `columns`/`relations`) — a group not in `groups` is simply absent, not an
    empty list. Each group is atomic (never nested), matching
    DataSourceCatalogExportView's own documented contract exactly, since this
    *is* that view's body, just callable directly."""
    data = {}
    if "ds" in groups:
        data["datasource"] = DataSourceSerializer(datasource).data
    if "tables" in groups:
        tables = DsTable.objects.filter(datasource=datasource).order_by("schema_name", "table_name")
        data["tables"] = DsTableListSerializer(tables, many=True).data
    if "columns" in groups:
        columns = (
            DsColumn.objects.filter(ds_table__datasource=datasource)
            .select_related("ds_table")
            .order_by("ds_table__schema_name", "ds_table__table_name", "ordinal_position")
        )
        data["columns"] = DsColumnSerializer(columns, many=True).data
    if "relations" in groups:
        relations = (
            TableRelation.objects.filter(from_column__ds_table__datasource=datasource)
            | TableRelation.objects.filter(to_column__ds_table__datasource=datasource)
        ).distinct().select_related("from_column__ds_table", "to_column__ds_table")
        data["relations"] = TableRelationSerializer(relations, many=True).data
    return data
