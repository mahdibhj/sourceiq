"""Configurable quality rules and referential-integrity checks — the part of
Data Quality & Integrity that *does* query a source.

Every check is one COUNT query (plus, when the datasource's data-exposure
policy allows reading values, one tiny sample query) built here and executed
through `run_read_only_query`, i.e. through `validate_read_only_select` and the
connector's read-only session and statement timeout. Nothing in this module
opens its own connection.

Query building:
- identifiers come from our own catalogue (`DsTable`/`DsColumn`) and are
  always quoted by the target dialect's SQLAlchemy identifier preparer;
- user-supplied values (accepted values, bounds, patterns) are validated by
  `validate_rule` and rendered by `_SafeLiteral`, which escapes them for the
  dialect (`'` doubled; on PostgreSQL a value holding a backslash becomes an
  `E'…'` string so it means the same whatever `standard_conforming_strings`
  says). The connector API takes one SQL string, not parameters, which is
  why literals are rendered rather than bound.

`regex` exists on PostgreSQL only (`~`): SQL Server has no regular
expressions, so such a rule is refused at validation with a pointer to the
`like` type.
"""

import decimal
import math
import time

import sqlalchemy as sa
from django.db.models import Q
from sqlalchemy.dialects import mssql as mssql_dialect
from sqlalchemy.dialects import postgresql as postgresql_dialect
from sqlalchemy.sql import quoted_name

from apps.datasources.connectors import UnsafeQueryError, run_read_only_query, validate_read_only_select

from .data_exposure import policy_for_table
from .models import QualityCheckResult, QualityRule, TableRelation

# Each check is a full-table aggregate at worst: bounded by the source's own
# statement timeout rather than by sampling, so a verdict is never a guess.
CHECK_TIMEOUT_SECONDS = 60
SAMPLE_VALUE_COUNT = 5
# Results kept per rule / relation. Screens read the latest; a few earlier
# runs make "it broke since yesterday" answerable without unbounded growth.
HISTORY_PER_TARGET = 10
MAX_ACCEPTED_VALUES = 200
MAX_PATTERN_LENGTH = 500
MAX_VALUE_LENGTH = 500

SUPPORTED_DIALECTS = ("postgresql", "mssql")
COLUMN_RULE_TYPES = {
    QualityRule.RuleType.NOT_NULL,
    QualityRule.RuleType.UNIQUE,
    QualityRule.RuleType.ACCEPTED_VALUES,
    QualityRule.RuleType.RANGE,
    QualityRule.RuleType.REGEX,
    QualityRule.RuleType.LIKE,
}
TABLE_RULE_TYPES = {QualityRule.RuleType.ROW_COUNT_MIN, QualityRule.RuleType.CUSTOM_SQL}


class RuleValidationError(ValueError):
    """A rule that cannot be checked as declared. `field` names the input."""

    def __init__(self, message, field="params"):
        super().__init__(message)
        self.field = field


class CheckNotSupported(Exception):
    """The datasource's type has no query builder (an API source)."""


# --- dialects & literals ------------------------------------------------------


def _postgresql():
    dialect = postgresql_dialect.dialect()
    # A bare PG dialect assumes `standard_conforming_strings = off` and doubles
    # every backslash in rendered literals; `_SafeLiteral` escapes them itself
    # (inside an E'' string, which is correct under either setting).
    dialect._backslash_escapes = False
    return dialect


_DIALECT_FACTORIES = {"postgresql": _postgresql, "mssql": mssql_dialect.dialect}


def dialect_for(code):
    factory = _DIALECT_FACTORIES.get(code)
    if factory is None:
        raise CheckNotSupported(f"Quality checks are not supported for '{code}' data sources.")
    return factory()


class _SafeLiteral(sa.types.UserDefinedType):
    """A string literal rendered with the target dialect's escaping."""

    cache_ok = True

    def get_col_spec(self, **kw):
        return "TEXT"

    def literal_processor(self, dialect):
        def process(value):
            text = str(value)
            if dialect.name == "mssql":
                return "N'" + text.replace("'", "''") + "'"
            if "\\" in text:
                return "E'" + text.replace("\\", "\\\\").replace("'", "''") + "'"
            return "'" + text.replace("'", "''") + "'"

        return process


def _literal(value):
    """Numbers stay numbers (compared numerically); everything else is a
    string literal the database coerces to the column's type."""
    if isinstance(value, bool):
        return sa.literal(str(value).lower(), _SafeLiteral())
    if isinstance(value, int):
        return sa.literal(value, sa.BigInteger())
    if isinstance(value, (float, decimal.Decimal)):
        return sa.literal(decimal.Decimal(str(value)), sa.Numeric())
    return sa.literal(str(value), _SafeLiteral())


def _ident(name):
    return quoted_name(name, quote=True)


def _table(ds_table, columns=(), alias=None):
    table = sa.table(
        _ident(ds_table.table_name),
        *[sa.column(_ident(name)) for name in dict.fromkeys(columns)],
        schema=_ident(ds_table.schema_name) if ds_table.schema_name else None,
    )
    return table.alias(alias) if alias else table


def _count(dialect_name):
    # COUNT(*) is an INT on SQL Server and overflows past 2^31 rows.
    return sa.func.count_big(sa.literal_column("*")) if dialect_name == "mssql" else sa.func.count()


def _as_text(column):
    # A length-less Unicode renders VARCHAR on PostgreSQL and NVARCHAR(max) on
    # SQL Server (UnicodeText would be the deprecated NTEXT there) — LIKE / ~
    # then work whatever the column's own type.
    return sa.cast(column, sa.Unicode())


def compile_sql(statement, dialect):
    return str(statement.compile(dialect=dialect, compile_kwargs={"literal_binds": True}))


# --- validation ---------------------------------------------------------------


def _number(raw, field):
    if isinstance(raw, bool):
        raise RuleValidationError(f"{field} must be a number.", field)
    if isinstance(raw, (int, float)):
        if isinstance(raw, float) and not math.isfinite(raw):
            raise RuleValidationError(f"{field} must be a finite number.", field)
        return raw
    raise RuleValidationError(f"{field} must be a number.", field)


def _bound(raw, field):
    """A range bound: a number, or a short string (a date, a code) the
    database compares in the column's own type."""
    if raw is None or raw == "":
        return None
    if isinstance(raw, str):
        if len(raw) > MAX_VALUE_LENGTH:
            raise RuleValidationError(f"{field} is too long.", field)
        return raw
    return _number(raw, field)


def validate_rule(rule_type, params, ds_table, column, dialect_code):
    """Checks a rule against its target and the source dialect, and returns
    the normalized `params` to store. Raises `RuleValidationError`."""
    params = params if isinstance(params, dict) else {}
    if rule_type not in QualityRule.RuleType.values:
        raise RuleValidationError(f"Unknown rule type {rule_type!r}.", "rule_type")
    if rule_type in COLUMN_RULE_TYPES:
        if column is None:
            raise RuleValidationError("This rule type needs a column.", "column")
        if column.ds_table_id != ds_table.id:
            raise RuleValidationError("The column must belong to the rule's table.", "column")
    elif column is not None:
        raise RuleValidationError("This rule type applies to a whole table, not a column.", "column")

    if rule_type != QualityRule.RuleType.CUSTOM_SQL and dialect_code not in SUPPORTED_DIALECTS:
        raise RuleValidationError(
            f"Only custom SQL rules are available for '{dialect_code}' data sources.", "rule_type"
        )

    if rule_type in (QualityRule.RuleType.NOT_NULL, QualityRule.RuleType.UNIQUE):
        return {}

    if rule_type == QualityRule.RuleType.ACCEPTED_VALUES:
        values = params.get("values")
        if not isinstance(values, list) or not values:
            raise RuleValidationError("values must be a non-empty list.")
        if len(values) > MAX_ACCEPTED_VALUES:
            raise RuleValidationError(f"At most {MAX_ACCEPTED_VALUES} accepted values.")
        cleaned = []
        for value in values:
            if isinstance(value, str):
                if len(value) > MAX_VALUE_LENGTH:
                    raise RuleValidationError("An accepted value is too long.")
                cleaned.append(value)
            elif isinstance(value, (int, float)) and not isinstance(value, bool):
                cleaned.append(_number(value, "values"))
            else:
                raise RuleValidationError("Accepted values must be strings or numbers.")
        return {"values": list(dict.fromkeys(cleaned))}

    if rule_type == QualityRule.RuleType.RANGE:
        low = _bound(params.get("min"), "min")
        high = _bound(params.get("max"), "max")
        if low is None and high is None:
            raise RuleValidationError("Give a min, a max or both.")
        if isinstance(low, (int, float)) and isinstance(high, (int, float)) and low > high:
            raise RuleValidationError("min must not be greater than max.")
        return {"min": low, "max": high}

    if rule_type in (QualityRule.RuleType.REGEX, QualityRule.RuleType.LIKE):
        if rule_type == QualityRule.RuleType.REGEX and dialect_code == "mssql":
            raise RuleValidationError(
                "SQL Server has no regular expressions — use a LIKE pattern rule instead.", "rule_type"
            )
        pattern = params.get("pattern")
        if not isinstance(pattern, str) or not pattern:
            raise RuleValidationError("pattern is required.")
        if len(pattern) > MAX_PATTERN_LENGTH:
            raise RuleValidationError(f"pattern must be at most {MAX_PATTERN_LENGTH} characters.")
        return {"pattern": pattern}

    if rule_type == QualityRule.RuleType.ROW_COUNT_MIN:
        raw = params.get("min_rows")
        if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
            raise RuleValidationError("min_rows must be a whole number, 0 or more.")
        return {"min_rows": raw}

    # custom_sql
    sql = params.get("sql")
    if not isinstance(sql, str) or not sql.strip():
        raise RuleValidationError("sql is required.")
    try:
        validate_read_only_select(sql, dialect=dialect_code if dialect_code in SUPPORTED_DIALECTS else None)
    except UnsafeQueryError as exc:
        raise RuleValidationError(f"sql must be a single read-only SELECT: {exc}") from exc
    return {"sql": sql.strip().rstrip(";").strip()}


# --- query building -----------------------------------------------------------


def _violation_predicate(rule, column):
    """WHERE clause selecting the rows that break a column rule."""
    rule_type, params = rule.rule_type, rule.params or {}
    if rule_type == QualityRule.RuleType.NOT_NULL:
        return column.is_(None)
    if rule_type == QualityRule.RuleType.ACCEPTED_VALUES:
        return sa.and_(column.isnot(None), column.not_in([_literal(v) for v in params["values"]]))
    if rule_type == QualityRule.RuleType.RANGE:
        outside = []
        if params.get("min") is not None:
            outside.append(column < _literal(params["min"]))
        if params.get("max") is not None:
            outside.append(column > _literal(params["max"]))
        return sa.and_(column.isnot(None), sa.or_(*outside))
    if rule_type == QualityRule.RuleType.REGEX:
        return sa.and_(column.isnot(None), sa.not_(_as_text(column).op("~")(_literal(params["pattern"]))))
    if rule_type == QualityRule.RuleType.LIKE:
        return sa.and_(column.isnot(None), _as_text(column).not_like(_literal(params["pattern"])))
    raise ValueError(f"No predicate for {rule_type}")


def build_rule_queries(rule, dialect):
    """(count_sql, sample_sql_or_None) for `rule` in `dialect`. The count
    query returns one row whose first column is the number of violating rows
    (for `row_count_min`: the table's row count)."""
    rule_type = rule.rule_type
    if rule_type == QualityRule.RuleType.CUSTOM_SQL:
        return rule.params["sql"], None

    ds_table = rule.ds_table
    if rule_type == QualityRule.RuleType.ROW_COUNT_MIN:
        table = _table(ds_table)
        return compile_sql(sa.select(_count(dialect.name).label("row_count")).select_from(table), dialect), None

    table = _table(ds_table, [rule.column.name])
    column = table.c[rule.column.name]

    if rule_type == QualityRule.RuleType.UNIQUE:
        duplicates = (
            sa.select(column.label("dup_value"), _count(dialect.name).label("occurrences"))
            .where(column.isnot(None))
            .group_by(column)
            .having(_count(dialect.name) > 1)
            .subquery("duplicates")
        )
        count = sa.select(sa.func.coalesce(sa.func.sum(duplicates.c.occurrences), 0).label("violations"))
        sample = sa.select(duplicates.c.dup_value).limit(SAMPLE_VALUE_COUNT)
        return compile_sql(count, dialect), compile_sql(sample, dialect)

    predicate = _violation_predicate(rule, column)
    count = sa.select(_count(dialect.name).label("violations")).select_from(table).where(predicate)
    sample = None
    if rule_type != QualityRule.RuleType.NOT_NULL:  # the sample of a null is null
        sample = sa.select(column).where(predicate).distinct().limit(SAMPLE_VALUE_COUNT)
        sample = compile_sql(sample, dialect)
    return compile_sql(count, dialect), sample


def relation_sides(relation):
    """(child_column, parent_column): the side whose values must exist on the
    other. A `one_to_many` relation is declared parent → child."""
    if relation.relation_type == TableRelation.RelationType.ONE_TO_MANY:
        return relation.to_column, relation.from_column
    return relation.from_column, relation.to_column


def build_orphan_queries(relation, dialect):
    """Counts non-null child values with no matching parent row."""
    child_col, parent_col = relation_sides(relation)
    child = _table(child_col.ds_table, [child_col.name], alias="child")
    parent = _table(parent_col.ds_table, [parent_col.name], alias="parent")
    fk, pk = child.c[child_col.name], parent.c[parent_col.name]
    missing = ~sa.exists(sa.select(sa.literal_column("1")).select_from(parent).where(pk == fk))
    count = sa.select(_count(dialect.name).label("orphans")).select_from(child).where(fk.isnot(None), missing)
    sample = sa.select(fk).select_from(child).where(fk.isnot(None), missing).distinct().limit(SAMPLE_VALUE_COUNT)
    return compile_sql(count, dialect), compile_sql(sample, dialect)


def integrity_status(relation):
    """(checkable, reason) for a relation's orphan check."""
    child_col, parent_col = relation_sides(relation)
    child_ds = child_col.ds_table.datasource
    if child_ds.id != parent_col.ds_table.datasource_id:
        return False, "Cross-datasource relation: the two sides live in different sources."
    if child_ds.db_type.code not in SUPPORTED_DIALECTS:
        return False, f"Orphan checks are not supported for '{child_ds.db_type.code}' data sources."
    return True, ""


# --- execution ----------------------------------------------------------------


def _first_cell_as_int(result, what):
    rows = result.get("rows") or []
    if not rows or not rows[0]:
        raise ValueError(f"The {what} query returned no row.")
    value = rows[0][0]
    if value is None:
        return 0
    try:
        number = decimal.Decimal(str(value))
    except decimal.InvalidOperation as exc:
        # The value itself is not echoed: a custom SQL rule chooses what its
        # first cell holds, and an error message must not become a way to read
        # a row out of a source whose exposure policy says no value leaves.
        raise ValueError(f"The {what} query must return a number, got a {type(value).__name__}.") from exc
    if number != number.to_integral_value():
        raise ValueError(f"The {what} query must return a whole number.")
    return int(number)


def _samples(datasource, sample_sql, ds_table):
    """A few violating values — never read when the datasource's policy is
    `metadata_only`. Best effort: a sample that fails (a type that refuses
    DISTINCT) leaves the verdict intact."""
    if not sample_sql or not policy_for_table(ds_table).collects_values:
        return []
    try:
        result = run_read_only_query(datasource, sample_sql, SAMPLE_VALUE_COUNT, CHECK_TIMEOUT_SECONDS)
    except Exception:  # noqa: BLE001 — see docstring
        return []
    return [row[0] for row in result["rows"][:SAMPLE_VALUE_COUNT]]


def _store(kind, target, datasource, user, **fields):
    lookup = {"rule": target} if kind == QualityCheckResult.Kind.RULE else {"relation": target}
    result = QualityCheckResult.objects.create(
        kind=kind, datasource=datasource, triggered_by=user, **lookup, **fields
    )
    stale = QualityCheckResult.objects.filter(**lookup).order_by("-checked_at", "-id").values_list("id", flat=True)[
        HISTORY_PER_TARGET:
    ]
    stale_ids = list(stale)
    if stale_ids:
        QualityCheckResult.objects.filter(id__in=stale_ids).delete()
    return result


def _error_message(exc, rule, ds_table):
    """What an `error` result says. Verbatim, except for a custom SQL rule on
    a source whose policy reads no value: a driver error quotes the value it
    choked on (`invalid input syntax for type integer: "<value>"`), so
    `SELECT CAST(secret AS int)` would read a value through the error."""
    if (
        rule.rule_type == QualityRule.RuleType.CUSTOM_SQL
        and not isinstance(exc, (UnsafeQueryError, RuleValidationError))
        and not policy_for_table(ds_table).collects_values
    ):
        return (
            f"The query failed ({type(exc).__name__}). The database's own message is withheld: this "
            "datasource's data exposure is 'metadata only', and that message can quote values."
        )
    return str(exc)[:2000]


def run_rule(rule, user=None):
    """Executes one rule and stores (and returns) its `QualityCheckResult`.
    Never raises for a source-side failure: that is an `error` result."""
    ds_table = rule.ds_table
    datasource = ds_table.datasource
    started = time.monotonic()
    count_sql = ""
    try:
        dialect_code = datasource.db_type.code
        # Re-validated at run time: the column may have been re-typed, the
        # datasource re-pointed, or the rule written before a guard existed.
        validate_rule(rule.rule_type, rule.params, ds_table, rule.column, dialect_code)
        if rule.rule_type == QualityRule.RuleType.CUSTOM_SQL:
            count_sql, sample_sql = rule.params["sql"], None
        else:
            count_sql, sample_sql = build_rule_queries(rule, dialect_for(dialect_code))
        result = run_read_only_query(datasource, count_sql, 1, CHECK_TIMEOUT_SECONDS)
        measured = _first_cell_as_int(result, "check")
        if rule.rule_type == QualityRule.RuleType.ROW_COUNT_MIN:
            shortfall = max(rule.params["min_rows"] - measured, 0)
            fields = {"violating_count": shortfall, "observed_value": measured, "sample_values": []}
            passed = shortfall == 0
        else:
            fields = {"violating_count": measured, "observed_value": None, "sample_values": []}
            passed = measured == 0
            if not passed:
                fields["sample_values"] = _samples(datasource, sample_sql, ds_table)
        status = QualityCheckResult.Status.PASSED if passed else QualityCheckResult.Status.FAILED
        return _store(
            QualityCheckResult.Kind.RULE,
            rule,
            datasource,
            user,
            status=status,
            executed_sql=count_sql,
            duration_ms=int((time.monotonic() - started) * 1000),
            **fields,
        )
    except Exception as exc:  # noqa: BLE001 — stored as an `error` result, surfaced verbatim
        return _store(
            QualityCheckResult.Kind.RULE,
            rule,
            datasource,
            user,
            status=QualityCheckResult.Status.ERROR,
            error_message=_error_message(exc, rule, ds_table),
            executed_sql=count_sql,
            duration_ms=int((time.monotonic() - started) * 1000),
        )


def run_orphan_check(relation, user=None):
    """Executes a relation's orphan check. The caller has already confirmed
    it is checkable (`integrity_status`)."""
    child_col, _ = relation_sides(relation)
    datasource = child_col.ds_table.datasource
    started = time.monotonic()
    count_sql = ""
    try:
        count_sql, sample_sql = build_orphan_queries(relation, dialect_for(datasource.db_type.code))
        result = run_read_only_query(datasource, count_sql, 1, CHECK_TIMEOUT_SECONDS)
        orphans = _first_cell_as_int(result, "orphan")
        samples = _samples(datasource, sample_sql, child_col.ds_table) if orphans else []
        return _store(
            QualityCheckResult.Kind.REFERENTIAL_INTEGRITY,
            relation,
            datasource,
            user,
            status=QualityCheckResult.Status.PASSED if orphans == 0 else QualityCheckResult.Status.FAILED,
            violating_count=orphans,
            sample_values=samples,
            executed_sql=count_sql,
            duration_ms=int((time.monotonic() - started) * 1000),
        )
    except Exception as exc:  # noqa: BLE001
        return _store(
            QualityCheckResult.Kind.REFERENTIAL_INTEGRITY,
            relation,
            datasource,
            user,
            status=QualityCheckResult.Status.ERROR,
            error_message=str(exc)[:2000],
            executed_sql=count_sql,
            duration_ms=int((time.monotonic() - started) * 1000),
        )


def datasource_relations(datasource_ids=None, project=None):
    """Relations touching the given datasources (or a whole project)."""
    qs = TableRelation.objects.select_related(
        "from_column__ds_table__datasource__db_type", "to_column__ds_table__datasource__db_type"
    )
    if project is not None:
        qs = qs.filter(from_column__ds_table__datasource__project=project)
    if datasource_ids:
        qs = qs.filter(
            Q(from_column__ds_table__datasource_id__in=datasource_ids)
            | Q(to_column__ds_table__datasource_id__in=datasource_ids)
        )
    return qs.order_by(
        "from_column__ds_table__datasource__name",
        "from_column__ds_table__schema_name",
        "from_column__ds_table__table_name",
        "from_column__name",
        "id",
    )


def run_datasource_checks(datasource, user=None):
    """Every enabled rule, then every checkable relation of `datasource`,
    sequentially (one connection at a time — bounded load on the source).
    Returns a small summary."""
    rules = (
        QualityRule.objects.filter(ds_table__datasource=datasource, is_enabled=True)
        .select_related("ds_table__datasource__db_type", "column")
        .order_by("id")
    )
    summary = {"rules": 0, "relations": 0, "not_checkable": 0, "passed": 0, "failed": 0, "error": 0}
    for rule in rules:
        result = run_rule(rule, user)
        summary["rules"] += 1
        summary[result.status] += 1

    relations = datasource_relations(project=datasource.project).filter(
        Q(from_column__ds_table__datasource=datasource) | Q(to_column__ds_table__datasource=datasource)
    )
    for relation in relations:
        checkable, _ = integrity_status(relation)
        if not checkable:
            summary["not_checkable"] += 1
            continue
        result = run_orphan_check(relation, user)
        summary["relations"] += 1
        summary[result.status] += 1
    return summary


# --- reading results ----------------------------------------------------------


def latest_results(kind, target_ids):
    """{target_id: latest QualityCheckResult} — one query, newest first."""
    if not target_ids:
        return {}
    field = "rule_id" if kind == QualityCheckResult.Kind.RULE else "relation_id"
    rows = (
        QualityCheckResult.objects.filter(kind=kind, **{f"{field}__in": list(target_ids)})
        .order_by(field, "-checked_at", "-id")
        .distinct(field)
    )
    return {getattr(row, field): row for row in rows}


def checks_summary(project, datasource_ids=None):
    """The `checks` block of `GET /projects/<id>/quality/`."""
    rules = QualityRule.objects.filter(ds_table__datasource__project=project)
    if datasource_ids:
        rules = rules.filter(ds_table__datasource_id__in=datasource_ids)
    rule_ids = list(rules.values_list("id", flat=True))
    enabled_count = rules.filter(is_enabled=True).count()
    rule_results = latest_results(QualityCheckResult.Kind.RULE, rule_ids)

    relations = list(datasource_relations(datasource_ids, project=project))
    checkable_ids = [r.id for r in relations if integrity_status(r)[0]]
    relation_results = latest_results(QualityCheckResult.Kind.REFERENTIAL_INTEGRITY, checkable_ids)

    counts = {"passed": 0, "failed": 0, "error": 0}
    for result in list(rule_results.values()) + list(relation_results.values()):
        counts[result.status] += 1
    every = list(rule_results.values()) + list(relation_results.values())
    return {
        "rule_count": len(rule_ids),
        "enabled_rule_count": enabled_count,
        "last_run_at": max((r.checked_at for r in every), default=None),
        **counts,
        "relations_checkable": len(checkable_ids),
        "relations_not_checkable": len(relations) - len(checkable_ids),
        "orphan_relations": sum(
            1 for r in relation_results.values() if r.status == QualityCheckResult.Status.FAILED
        ),
    }
