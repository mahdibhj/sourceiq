"""SQL Server's CLR types — `geography`, `geometry`, `hierarchyid` — for
SQLAlchemy reflection.

SQLAlchemy's mssql dialect doesn't know them: it reflects such a column as
`NullType` (with a warning), which made the catalogue show its type as "NULL"
and made profiling fail for the whole table — `COUNT(geography_column)` is an
error on SQL Server ("Operand data type geography is invalid for count
operator"), and profiling is one aggregate query per table. Found on
AdventureWorks (`Person.Address.SpatialLocation`,
`HumanResources.Employee.OrganizationNode`), whose CLR columns are typical of
real SQL Server schemas.

Registering them in the dialect's `ischema_names` (only where SQLAlchemy has
no type of its own for the name) gives them a real type, so:

- the catalogue labels them `GEOGRAPHY` / `GEOMETRY` / `HIERARCHYID`;
- profiling knows which aggregates each accepts (`catalog.profiling`);
- their values read as text instead of the CLR's binary serialisation: a
  hierarchyid as its path (`/1/3/`), a spatial value as WKT
  (`POINT (-122.16 47.78)`).

Read-only by nature: these classes only change how a SELECT renders.
"""

from sqlalchemy import cast, types
from sqlalchemy.dialects.mssql import NVARCHAR
from sqlalchemy.dialects.mssql import base as mssql_base
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.functions import FunctionElement


class st_as_text(FunctionElement):  # noqa: N801 — SQLAlchemy's convention for SQL functions
    """`<expr>.STAsText()` — the WKT form of a spatial value. A method call,
    not a function, in T-SQL; it needs a column reference of at most three
    parts (`alias.column`), which is why profiling selects from an alias."""

    type = types.Unicode()
    name = "st_as_text"
    inherit_cache = True


@compiles(st_as_text)
def _compile_st_as_text(element, compiler, **kw):
    return f"{compiler.process(element.clauses, **kw)}.STAsText()"


class Geography(types.UserDefinedType):
    cache_ok = True
    # Spatial values accept no comparison and no aggregate but IS NULL: no
    # COUNT(column), no DISTINCT, no MIN/MAX (`catalog.profiling`).
    is_spatial = True

    def get_col_spec(self, **kw):
        return "GEOGRAPHY"

    def column_expression(self, col):
        return st_as_text(col)


class Geometry(Geography):
    def get_col_spec(self, **kw):
        return "GEOMETRY"


class HierarchyId(types.UserDefinedType):
    """Comparable (MIN/MAX and DISTINCT work natively); rendered as its path."""

    cache_ok = True

    def get_col_spec(self, **kw):
        return "HIERARCHYID"

    def column_expression(self, col):
        return cast(col, NVARCHAR(4000))


SPATIAL_TYPES = (Geography, Geometry)

for _name, _type in (("geography", Geography), ("geometry", Geometry), ("hierarchyid", HierarchyId)):
    mssql_base.ischema_names.setdefault(_name, _type)
