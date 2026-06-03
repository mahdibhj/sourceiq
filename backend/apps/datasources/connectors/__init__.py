"""Datasource connectors — one class per kind of source, behind one interface
(`base.Connector`, API_DATASOURCES.md).

The module-level functions below are the entry points the rest of the code
already used when this was a single `connectors.py`; they keep their exact
signatures and delegate to the datasource's connector.
"""

from ..models import DBType
from .api import ApiConnector, ODataConnector, RestApiConnector
from .base import Connector, Dialect
from .readonly import (
    CONNECT_TIMEOUT_SECONDS,
    PREVIEW_ROW_CAP,
    PREVIEW_TIMEOUT_SECONDS,
    UnsafeQueryError,
    _json_safe,
    validate_read_only_select,
)
from .sql import MssqlConnector, PostgresConnector, SqlConnector

_CONNECTORS_BY_CODE = {
    "postgresql": PostgresConnector,
    "mssql": MssqlConnector,
}
_API_CONNECTORS_BY_CODE = {
    "rest_api": RestApiConnector,
    "odata": ODataConnector,
}


def get_connector(datasource) -> Connector:
    """The connector for `datasource`'s type. An unknown code falls back to the
    generic SqlConnector: catalog work still goes through SQLAlchemy with the
    type's own driver, while the live operations report the type as
    unsupported — the same split the code had before this registry.

    An API type never falls back to SqlConnector: an unknown API code gets the
    base `Connector`, which reports it unsupported everywhere rather than
    handing a URL to SQLAlchemy as if "http" were a driver."""
    if datasource.db_type.kind == DBType.Kind.API:
        return _API_CONNECTORS_BY_CODE.get(datasource.db_type.code, Connector)(datasource)
    return _CONNECTORS_BY_CODE.get(datasource.db_type.code, SqlConnector)(datasource)


def test_connection(datasource) -> tuple[bool, str]:
    return get_connector(datasource).test_connection()


def run_read_only_query(
    datasource, sql: str, row_limit: int = PREVIEW_ROW_CAP, timeout_seconds: int = PREVIEW_TIMEOUT_SECONDS
) -> dict:
    """Executes `sql` against `datasource`'s live connection for interactive
    preview (SQL_DEV.md §4) — see `Connector.run_read_only_query`."""
    return get_connector(datasource).run_read_only_query(sql, row_limit, timeout_seconds)


def build_select_top_n(datasource, schema_name: str, table_name: str, n: int = PREVIEW_ROW_CAP) -> str:
    return get_connector(datasource).build_select_top_n(schema_name, table_name, n)


__all__ = [
    "ApiConnector",
    "ODataConnector",
    "RestApiConnector",
    "CONNECT_TIMEOUT_SECONDS",
    "PREVIEW_ROW_CAP",
    "PREVIEW_TIMEOUT_SECONDS",
    "Connector",
    "Dialect",
    "MssqlConnector",
    "PostgresConnector",
    "SqlConnector",
    "UnsafeQueryError",
    "_json_safe",
    "build_select_top_n",
    "get_connector",
    "run_read_only_query",
    "test_connection",
    "validate_read_only_select",
]
