"""Deterministic data profiling — one aggregate query per table (not one per stat),
per CATALOG_APP.md. Percentages are never stored, only the raw counts; the
serializer computes null_percentage/distinct_percentage on read.
"""

import datetime
import decimal
import uuid

import sqlalchemy
from sqlalchemy import case, func, select
from sqlalchemy.dialects import mssql

from apps.datasources.connectors import get_connector

from .connections import get_engine
from .data_exposure import policy_for_table
from .mssql_types import SPATIAL_TYPES

DISTINCT_VALUES_THRESHOLD = 20
SAMPLE_ROW_COUNT = 10
# A binary value longer than this is stored truncated, with its size (`_to_jsonable`).
BINARY_VALUE_MAX_BYTES = 32

# MIN/MAX aren't meaningful (or portably supported) for these column types — e.g.
# PostgreSQL has no built-in MIN/MAX aggregate for boolean OR uuid (mssql's
# UNIQUEIDENTIFIER — e.g. AdventureWorks' ubiquitous `rowguid` columns — is a
# sqlalchemy.Uuid subclass, so this covers both dialects with one entry). "Smallest/
# largest GUID" isn't meaningful information anyway, so this is a free skip.
# mssql's legacy LOB types (ntext/text/image — deprecated in favor of
# nvarchar(max)/varchar(max)/varbinary(max), but still real columns in older
# real-world schemas) plus xml reject comparison operators outright at the SQL
# Server level, which MIN/MAX need — same restriction class, same skip list.
_SKIP_MIN_MAX_TYPES = (
    sqlalchemy.JSON,
    sqlalchemy.LargeBinary,
    sqlalchemy.Boolean,
    sqlalchemy.Uuid,
    mssql.NTEXT,
    mssql.TEXT,
    mssql.IMAGE,
    mssql.XML,
)

# Those same mssql types also reject DISTINCT *and* plain COUNT(column)
# outright — "Operand data type ntext/xml is invalid for count operator" turns
# out to fire even without DISTINCT (verified live against real ntext and xml
# columns; SQL Server disallows these types in any comparison/aggregate
# context except `IS NULL` and `LIKE`) — discovered when profiling silently
# stopped completing for real tables containing them, since this is one
# aggregate query per table (module docstring): one unsupported column
# previously failed the *entire* table's profiling, not just that column's
# stats.
_SKIP_DISTINCT_TYPES = (mssql.NTEXT, mssql.TEXT, mssql.IMAGE, mssql.XML)

# `mssql.TEXT` *is* the generic `sqlalchemy.TEXT` (re-exported, not a subclass),
# so an unconditional isinstance check would also catch every PostgreSQL `text`
# column and silently drop its distinct count and min/max. The LOB restriction
# is SQL Server's, so the skips below only apply on that dialect.
_GENERIC_SKIP_MIN_MAX_TYPES = (sqlalchemy.JSON, sqlalchemy.LargeBinary, sqlalchemy.Boolean, sqlalchemy.Uuid)

# SQL Server's spatial CLR types accept nothing but IS NULL either
# (`catalog.mssql_types`).
_SKIP_DISTINCT_TYPES = (*_SKIP_DISTINCT_TYPES, *SPATIAL_TYPES)


def _is_unknown(column_type):
    # A type SQLAlchemy could not reflect (it warned and gave NullType): what
    # aggregates it accepts is unknown, and a single refused one would fail
    # the whole table's profiling. Its null count is still exact.
    return isinstance(column_type, sqlalchemy.types.NullType)


def _skips_distinct(column_type, dialect_name):
    if _is_unknown(column_type):
        return True
    return dialect_name == "mssql" and isinstance(column_type, _SKIP_DISTINCT_TYPES)


def _skips_min_max(column_type, dialect_name):
    if isinstance(column_type, _GENERIC_SKIP_MIN_MAX_TYPES) or _is_unknown(column_type):
        return True
    return dialect_name == "mssql" and isinstance(column_type, _SKIP_DISTINCT_TYPES)


def profile_table(ds_table):
    get_connector(ds_table.datasource).profile_table(ds_table)


def profile_sql_table(ds_table):
    """The SQLAlchemy implementation behind `SqlConnector.profile_table`."""
    from .models import DsColumn

    engine = get_engine(ds_table.datasource)
    try:
        metadata = sqlalchemy.MetaData()
        reflected = sqlalchemy.Table(
            ds_table.table_name, metadata, autoload_with=engine, schema=ds_table.schema_name or None
        )
        # Queried through an alias: a column then renders as `profiled.col`
        # rather than `schema.table.col`, which SQL Server's method-call
        # syntax (`col.STAsText()`, `catalog.mssql_types`) requires — on a
        # four-part name it is read as a remote function reference.
        table = reflected.alias("profiled")
        columns = list(table.columns)

        dialect_name = engine.dialect.name
        agg_exprs = [func.count().label("__row_count__")]
        for column in columns:
            if _skips_distinct(column.type, dialect_name):
                # COUNT(column) itself — not just COUNT(DISTINCT ...) — fails
                # for these types ("Operand data type ntext is invalid for
                # count operator"), so null_count is computed via IS NULL
                # instead, one of the few operations SQL Server still permits
                # on them.
                agg_exprs.append(
                    func.coalesce(func.sum(case((column.is_(None), 1), else_=0)), 0).label(
                        f"{column.name}__null_count"
                    )
                )
            else:
                agg_exprs.append((func.count() - func.count(column)).label(f"{column.name}__null_count"))
                agg_exprs.append(func.count(func.distinct(column)).label(f"{column.name}__distinct_count"))
            if not _skips_min_max(column.type, dialect_name):
                agg_exprs.append(func.min(column).label(f"{column.name}__min"))
                agg_exprs.append(func.max(column).label(f"{column.name}__max"))

        # `metadata_only` is not "collect it and don't send it" — it is "never
        # read it". Two of the three passes below are skipped entirely, which
        # makes the strictest setting also the fastest one
        # (DATA_FLOW.md, apps/catalog/data_exposure.py).
        policy = policy_for_table(ds_table)

        with engine.connect() as conn:
            row = conn.execute(select(*agg_exprs)).mappings().first()
            sample_rows = (
                [dict(r) for r in conn.execute(select(table).limit(SAMPLE_ROW_COUNT)).mappings()]
                if policy.collects_values
                else []
            )

            row_count = row["__row_count__"]
            stats_by_column = {}
            for column in columns:
                stats = {"null_count": row[f"{column.name}__null_count"]}
                distinct_key = f"{column.name}__distinct_count"
                if distinct_key in row:
                    stats["distinct_count"] = row[distinct_key]
                min_key = f"{column.name}__min"
                # MIN/MAX are values, not measurements — the oldest date, the
                # largest amount — so they follow the same rule as the rest.
                if min_key in row and policy.collects_values:
                    stats["min"] = _to_jsonable(row[min_key])
                    stats["max"] = _to_jsonable(row[f"{column.name}__max"])
                stats_by_column[column.name] = stats

            # Second, narrower pass: capture the actual distinct values for
            # low-cardinality columns — this seeds Schema Narrator's value_domain.
            # `.get(...)` here, not a plain lookup: _SKIP_DISTINCT_TYPES columns
            # have no "distinct_count" key at all, same reasoning as MIN/MAX above,
            # and DISTINCT itself would fail for them the same way COUNT(DISTINCT)
            # already does.
            for column in (columns if policy.collects_values else []):
                distinct_count = stats_by_column[column.name].get("distinct_count")
                if distinct_count is not None and distinct_count <= DISTINCT_VALUES_THRESHOLD:
                    values = [
                        _to_jsonable(r[0])
                        for r in conn.execute(select(column).distinct().limit(DISTINCT_VALUES_THRESHOLD + 1))
                    ]
                    stats_by_column[column.name]["distinct_values"] = values
    finally:
        engine.dispose()

    ds_table.row_count = row_count
    ds_table.profiling_data = {
        "sample_rows": [{k: _to_jsonable(v) for k, v in r.items()} for r in sample_rows]
    }
    ds_table.save(update_fields=["row_count", "profiling_data"])

    for column in DsColumn.objects.filter(ds_table=ds_table):
        if column.name in stats_by_column:
            column.profiling_stats = stats_by_column[column.name]
            column.save(update_fields=["profiling_stats"])


def _to_jsonable(value):
    # datetime.datetime is itself a datetime.date subclass, so this branch
    # already covers both; datetime.time (e.g. SQL Server's TIME columns) is
    # not, and isn't JSON-serializable on its own either — same treatment.
    if isinstance(value, (datetime.date, datetime.datetime, datetime.time)):
        return value.isoformat()
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    # binary/varbinary columns come back as raw bytes — not JSON-serializable
    # either; hex is the standard, readable representation for this. A long
    # value (a photo, a Word document) keeps only its first bytes — enough to
    # recognise a file signature — and its size: whole, ten sample rows of
    # AdventureWorks' `Production.ProductPhoto` were 430 KB of hex in
    # `profiling_data`, served by the API and fed to the Schema Narrator.
    if isinstance(value, (bytes, bytearray)):
        if len(value) > BINARY_VALUE_MAX_BYTES:
            return f"{bytes(value[:BINARY_VALUE_MAX_BYTES]).hex()}… ({len(value)} bytes)"
        return value.hex()
    return value
