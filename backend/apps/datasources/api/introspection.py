"""Introspecting an API datasource into the catalog (API_DATASOURCES.md,
§7.2, §8).

The API counterpart of `catalog/introspection.py`, with the same promise:
idempotent, structural fields only. Re-running refreshes names, types, keys and
the extraction layout; it never touches what a human or the Narrator wrote
(description, grain, roles…), and it never deletes a column — a field missing
from a new REST sample may just be sparse, not gone (§6.2).
"""

from django.db import transaction

from apps.catalog.models import DsColumn, DsTable, TableRelation

from ..models import ApiEndpoint, ApiTableBinding
from . import limits, odata
from .fetch import fetch_records
from .flatten import PARENT_ROW_KEY, ROW_KEY, infer_schema
from .http import ApiRequestError


def list_endpoints(datasource):
    """What the "pick tables to introspect" dialog offers: one entry per
    active endpoint, grouped like schemas. Child tables aren't listed — they
    come with their endpoint."""
    groups = {}
    for endpoint in ApiEndpoint.objects.filter(datasource=datasource, is_active=True).order_by("group", "name"):
        groups.setdefault(endpoint.group, []).append(endpoint.name)
    return [{"schema_name": group, "tables": names} for group, names in groups.items()]


def introspect(connector, tables=None):
    datasource = connector.datasource
    endpoints = ApiEndpoint.objects.filter(datasource=datasource, is_active=True)
    if tables is not None:
        wanted = {tuple(pair) for pair in tables}
        endpoints = [e for e in endpoints if (e.group, e.name) in wanted]

    with connector.client() as client:
        if connector.is_odata:
            metadata = odata.parse_metadata(client.get("$metadata", headers={"Accept": "application/xml"}).text)
        written = {}
        for endpoint in endpoints:
            if connector.is_odata:
                schema = _odata_schema(metadata, endpoint)
            else:
                # The one place a REST source is read without a value policy:
                # the shape of the data can't be known without looking at some
                # of it. Read in memory, never stored (§9).
                sample = fetch_records(client, endpoint, limits.INTROSPECTION_SAMPLE_RECORDS, is_odata=False)
                schema = infer_schema(sample.records, name=endpoint.name, primary_key=endpoint.primary_key or ())
            written[endpoint.pk] = write_catalog(datasource, endpoint, schema)

    if connector.is_odata:
        _write_declared_relations(datasource, metadata)
    return written


def _odata_schema(metadata, endpoint):
    entity_type = odata.entity_type_for(metadata, endpoint)
    schema, key = odata.table_schema(metadata, entity_type, name=endpoint.name)
    # Declared by the service, not typed in: the key and type are refreshed
    # from $metadata on every introspection (§3.4).
    if endpoint.odata_entity_type != entity_type or list(endpoint.primary_key or []) != key:
        endpoint.odata_entity_type = entity_type
        endpoint.primary_key = key
        endpoint.save(update_fields=["odata_entity_type", "primary_key", "updated_at"])
    return schema


@transaction.atomic
def write_catalog(datasource, endpoint, schema, parent=None):
    """Writes one table of `schema` and, recursively, its children. Returns
    the root binding."""
    table, _ = DsTable.objects.get_or_create(
        datasource=datasource, schema_name=endpoint.group, table_name=schema.name
    )
    existing = getattr(table, "api_binding", None) if table.pk else None
    if existing is not None and existing.endpoint_id != endpoint.pk:
        raise ApiRequestError(
            f"The table {endpoint.group}.{schema.name} already comes from endpoint "
            f"'{existing.endpoint.name}' — rename one of the two endpoints."
        )

    for position, column in enumerate(schema.columns):
        DsColumn.objects.update_or_create(
            ds_table=table,
            name=column.name,
            defaults={
                "data_type": column.data_type,
                "ordinal_position": position,
                "is_nullable": column.nullable,
                "is_primary_key": column.is_primary_key,
            },
        )

    # Merge rather than replace: a column a previous sample saw keeps its
    # path, so a preview still reads it when it shows up again.
    layout = schema.layout()
    if existing is not None:
        layout["columns"] = {**existing.layout.get("columns", {}), **layout["columns"]}
    binding, _ = ApiTableBinding.objects.update_or_create(
        ds_table=table,
        defaults={"endpoint": endpoint, "json_path": ".".join(schema.json_path), "parent": parent, "layout": layout},
    )
    table.save()  # recompute readiness now that columns exist, as catalog introspection does

    if parent is not None:
        _relate(table, PARENT_ROW_KEY, parent.ds_table, ROW_KEY)
    for child in schema.children:
        write_catalog(datasource, endpoint, child, parent=binding)
    return binding


def _relate(from_table, from_column, to_table, to_column):
    try:
        source = DsColumn.objects.get(ds_table=from_table, name=from_column)
        target = DsColumn.objects.get(ds_table=to_table, name=to_column)
    except DsColumn.DoesNotExist:
        return
    TableRelation.objects.get_or_create(
        from_column=source,
        to_column=target,
        defaults={"relation_type": TableRelation.RelationType.MANY_TO_ONE, "source": TableRelation.Source.GENERATED},
    )


def _write_declared_relations(datasource, metadata):
    """OData foreign keys declared in $metadata become relations, like a SQL
    database's — when both ends are catalogued, and only when each entity type
    maps to a single catalogued table (two entity sets of one type would make
    the target a guess). Navigations without a declared constraint are left
    to the Relationship Interpreter, as for a SQL database without FKs (§7.2)."""
    roots = ApiTableBinding.objects.filter(
        ds_table__datasource=datasource, parent__isnull=True
    ).select_related("ds_table", "endpoint")
    tables_by_type = {}
    for binding in roots:
        tables_by_type.setdefault(binding.endpoint.odata_entity_type, []).append(binding.ds_table)

    for relation in metadata.relations:
        dependents = tables_by_type.get(relation.dependent_type, [])
        principals = tables_by_type.get(relation.principal_type, [])
        if len(dependents) != 1 or len(principals) != 1:
            continue
        for dependent_prop, principal_prop in zip(relation.dependent_props, relation.principal_props):
            _relate(dependents[0], _column_for(dependents[0], dependent_prop), principals[0], _column_for(principals[0], principal_prop))


def _column_for(table, property_name):
    """The catalog column a top-level OData property became."""
    layout = table.api_binding.layout.get("columns", {})
    return next((name for name, path in layout.items() if path == [property_name]), "")
