from urllib.parse import quote_plus

from sqlalchemy import create_engine

from apps.datasources.connectors import get_connector

# Registers SQL Server's CLR types with SQLAlchemy's reflection before any
# engine built here reflects a table (see the module).
from . import mssql_types  # noqa: F401


def get_engine(datasource):
    driver = datasource.db_type.driver
    user = quote_plus(datasource.username)
    password = quote_plus(datasource.password_encrypted)
    url = f"{driver}://{user}:{password}@{datasource.host}:{datasource.port}/{datasource.database_name}"
    return create_engine(url, pool_pre_ping=True)


def resolve_schema(datasource):
    return datasource.schema_name or get_connector(datasource).default_schema
