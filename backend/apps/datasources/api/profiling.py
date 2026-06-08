"""Profiling an API table (API_DATASOURCES.md).

The same statistics as `catalog/profiling.py`, stored in the same shape, so
the Narrator and every screen read them without knowing the source was an
API — computed on a sample, in the same locked-down DuckDB as the preview, and
filtered by the same exposure policy.

Two differences, made visible rather than hidden:
- the statistics describe a sample: `profiling_data.sample_basis` says how
  many records and whether that was all of them;
- at `metadata_only`, nothing is read — not even to count nulls. SQL
  profiling still counts at that level because a database can count without
  handing over a value; an API cannot.
"""

from apps.catalog.data_exposure import policy_for_table
from apps.catalog.profiling import DISTINCT_VALUES_THRESHOLD, SAMPLE_ROW_COUNT, _to_jsonable

from . import limits
from .fetch import fetch_records
from .flatten import extract_rows, layout_tree
from .http import ApiRequestError
from .sandbox import load_table, open_sandbox, quote

# MIN/MAX aren't meaningful for these, same reasoning as the SQL skip list.
_NO_MIN_MAX = ("json", "boolean", "uuid")


def profile(connector, ds_table):
    binding = getattr(ds_table, "api_binding", None)
    if binding is None:
        raise ApiRequestError(f"{ds_table.schema_name}.{ds_table.table_name} has no endpoint behind it — introspect again.")
    endpoint = binding.endpoint
    is_root = binding.parent_id is None
    policy = policy_for_table(ds_table)

    with connector.client() as client:
        if not policy.collects_values:
            ds_table.row_count = _odata_count(client, endpoint) if connector.is_odata and is_root else None
            ds_table.profiling_data = {}
            ds_table.save(update_fields=["row_count", "profiling_data"])
            return

        fetched = fetch_records(client, endpoint, limits.PROFILING_SAMPLE_RECORDS, is_odata=connector.is_odata)
        rows = extract_rows(
            fetched.records, layout_tree(endpoint), primary_key=endpoint.primary_key or (), wanted={binding.id}
        )[binding.id]
        if fetched.complete:
            row_count = len(rows)
        elif is_root:
            row_count = _odata_count(client, endpoint) if connector.is_odata else fetched.total
        else:
            row_count = None  # a child table's full size is unknowable without reading every parent

    columns = list(ds_table.columns.order_by("ordinal_position").values_list("name", "data_type"))
    stats_by_column, sample_rows = _statistics(columns, rows)

    ds_table.row_count = row_count
    ds_table.profiling_data = {
        "sample_rows": sample_rows,
        "sample_basis": {"records": len(rows), "complete": fetched.complete},
    }
    ds_table.save(update_fields=["row_count", "profiling_data"])
    for column in ds_table.columns.all():
        if column.name in stats_by_column:
            column.profiling_stats = stats_by_column[column.name]
            column.save(update_fields=["profiling_stats"])


def _statistics(columns, rows):
    con = open_sandbox()
    try:
        load_table(con, "profile", "t", columns, rows)
        target = f"{quote('profile')}.{quote('t')}"
        expressions, labels = [], []
        for name, data_type in columns:
            column = quote(name)
            expressions += [f"count(*) - count({column})", f"count(DISTINCT {column})"]
            labels += [(name, "null_count"), (name, "distinct_count")]
            if (data_type or "").lower() not in _NO_MIN_MAX:
                expressions += [f"min({column})", f"max({column})"]
                labels += [(name, "min"), (name, "max")]
        values = con.execute(f"SELECT {', '.join(expressions)} FROM {target}").fetchone()

        stats = {name: {} for name, _ in columns}
        for (name, key), value in zip(labels, values):
            stats[name][key] = _to_jsonable(value)

        for name, _ in columns:
            if stats[name]["distinct_count"] <= DISTINCT_VALUES_THRESHOLD:
                distinct = con.execute(
                    f"SELECT DISTINCT {quote(name)} FROM {target} LIMIT {DISTINCT_VALUES_THRESHOLD + 1}"
                ).fetchall()
                stats[name]["distinct_values"] = [_to_jsonable(r[0]) for r in distinct]

        cursor = con.execute(f"SELECT * FROM {target} LIMIT {SAMPLE_ROW_COUNT}")
        names = [d[0] for d in cursor.description]
        sample_rows = [{n: _to_jsonable(v) for n, v in zip(names, row)} for row in cursor.fetchall()]
    finally:
        con.close()
    return stats, sample_rows


def _odata_count(client, endpoint):
    """`/$count` of the entity set, under the endpoint's own filter — a
    number, not a value. None if the service doesn't support it."""
    params = {k: v for k, v in (endpoint.query_params or {}).items() if k in ("$filter", "$search")}
    try:
        response = client.get(f"{endpoint.path.rstrip('/')}/$count", params=params, headers={"Accept": "text/plain"})
        return int(response.text.strip().lstrip("\ufeff"))
    except (ApiRequestError, ValueError):
        return None

