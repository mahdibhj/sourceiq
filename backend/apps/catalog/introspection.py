"""Deterministic schema introspection — populates DsTable/DsColumn structurally and
detects FK-shaped relationships into TableRelation. Idempotent: re-running only ever
refreshes structural fields, never touches semantic ones (description, grain,
column_role, ...) — see CATALOG_APP.md.
"""

import copy

import sqlalchemy
from django.db import reset_queries
from sqlalchemy.exc import CompileError

from apps.datasources.connectors import get_connector

from .connections import get_engine, resolve_schema
from .models import DsColumn, DsTable, TableRelation

# Under DEBUG=True, Django keeps every executed SQL query in memory
# (connection.queries) for the life of the request/task — fine for a handful
# of queries, but this loop can run into the thousands for a real multi-
# hundred-table datasource (several reflection queries per table). Clearing
# it periodically bounds memory growth *within* one call, not just between
# them (the Celery task_postrun reset in config/celery.py only covers the
# gap between separate task executions). Cheap/no-op when DEBUG is off.
_QUERY_LOG_RESET_INTERVAL = 25


def get_schema_preview(datasource):
    """Read-only listing of every schema and its table names — no DsTable/DsColumn
    rows are created. Powers the frontend's "pick tables to introspect" dialog."""
    return get_connector(datasource).list_objects()


def introspect_datasource(datasource, tables=None):
    """tables: optional iterable of (schema_name, table_name) pairs to restrict
    introspection to. None means "everything in the resolved default schema"
    (back-compat for direct/test calls — the HTTP endpoint always passes an
    explicit selection from the schema-preview picker)."""
    get_connector(datasource).introspect(tables=tables)


# The SQLAlchemy implementations behind `SqlConnector` — every relational
# connector shares them; only the system-schema list differs per engine.


def sql_schema_preview(datasource):
    engine = get_engine(datasource)
    try:
        inspector = sqlalchemy.inspect(engine)
        exclude = get_connector(datasource).system_schemas
        schema_names = sorted(
            s for s in inspector.get_schema_names() if s not in exclude and not s.startswith("pg_")
        )
        if not schema_names:
            schema_names = [resolve_schema(datasource)]
        return [
            {"schema_name": schema, "tables": sorted(inspector.get_table_names(schema=schema))}
            for schema in schema_names
        ]
    finally:
        engine.dispose()


def introspect_sql_datasource(datasource, tables=None):
    engine = get_engine(datasource)
    try:
        inspector = sqlalchemy.inspect(engine)
        if tables is None:
            schema = resolve_schema(datasource)
            tables = [(schema, name) for name in inspector.get_table_names(schema=schema)]

        for i, (schema, table_name) in enumerate(tables):
            _sync_table(inspector, datasource, schema, table_name)
            if i % _QUERY_LOG_RESET_INTERVAL == 0:
                reset_queries()

        for i, (schema, table_name) in enumerate(tables):
            _sync_relations(inspector, datasource, schema, table_name)
            if i % _QUERY_LOG_RESET_INTERVAL == 0:
                reset_queries()
    finally:
        engine.dispose()


def _sync_table(inspector, datasource, schema, table_name):
    ds_table, _ = DsTable.objects.get_or_create(datasource=datasource, schema_name=schema, table_name=table_name)

    columns = inspector.get_columns(table_name, schema=schema)
    pk_constraint = inspector.get_pk_constraint(table_name, schema=schema) or {}
    pk_columns = set(pk_constraint.get("constrained_columns") or [])

    for position, column in enumerate(columns):
        DsColumn.objects.update_or_create(
            ds_table=ds_table,
            name=column["name"],
            defaults={
                "data_type": _type_label(column["type"], inspector.dialect),
                "ordinal_position": position,
                "is_nullable": column.get("nullable", True),
                "is_primary_key": column["name"] in pk_columns,
            },
        )

    ds_table.save()  # recompute readiness now that columns exist


def _type_label(column_type, dialect):
    """The column's type as the source spells it — `NVARCHAR(max)`, not the
    generic `NVARCHAR` — without its collation, which belongs to the column,
    not the type, and turned every SQL Server string column into
    `NVARCHAR(50) COLLATE "SQL_Latin1_General_CP1_CI_AS"` (in PostgreSQL's
    quoting, at that)."""
    if getattr(column_type, "collation", None):
        column_type = copy.copy(column_type)
        column_type.collation = None
    try:
        label = column_type.compile(dialect=dialect)
    except CompileError:
        # A type SQLAlchemy could not reflect (NullType) has no DDL form.
        label = str(column_type)
    return label[: DsColumn._meta.get_field("data_type").max_length]


def _sync_relations(inspector, datasource, schema, table_name):
    try:
        ds_table = DsTable.objects.get(datasource=datasource, schema_name=schema, table_name=table_name)
    except DsTable.DoesNotExist:
        return

    for fk in inspector.get_foreign_keys(table_name, schema=schema):
        referred_schema = fk.get("referred_schema") or schema
        referred_table_name = fk.get("referred_table")
        if not referred_table_name:
            continue
        try:
            referred_ds_table = DsTable.objects.get(
                datasource=datasource, schema_name=referred_schema, table_name=referred_table_name
            )
        except DsTable.DoesNotExist:
            continue

        for local_col, referred_col in zip(fk.get("constrained_columns", []), fk.get("referred_columns", [])):
            try:
                from_column = DsColumn.objects.get(ds_table=ds_table, name=local_col)
                to_column = DsColumn.objects.get(ds_table=referred_ds_table, name=referred_col)
            except DsColumn.DoesNotExist:
                continue
            TableRelation.objects.get_or_create(
                from_column=from_column,
                to_column=to_column,
                defaults={
                    "relation_type": TableRelation.RelationType.MANY_TO_ONE,
                    "source": TableRelation.Source.GENERATED,
                },
            )

    ds_table.save()  # recompute readiness now that relations exist
