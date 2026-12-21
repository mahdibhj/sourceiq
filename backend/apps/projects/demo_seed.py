"""The AdventureWorks demo workspace (`manage.py seed_demo`, docs/DEMO.md).

Builds, through the same services the API and the Celery tasks call, a
workspace that shows every deterministic part of SourceIQ on Microsoft's
AdventureWorks sample running in the `adventureworks` compose service:

    user → organization → project → SQL Server datasource (read-only login)
    → introspection of every table (declared foreign keys become relations)
    → profiling → routines scan (views, procedures, functions + column lineage
    of the views) → example quality rules and their first run → two final
    worksheets, so the lineage and graph screens have something to show.

Everything runs synchronously, in this process. The Celery tasks are thin
wrappers around the same functions; calling those functions directly gives a
deterministic, ordered run with a timing and an error per step, does not
depend on a worker being up, and does not enqueue the LLM-backed Relationship
Interpreter that the `introspect_datasource` task fires after every
introspection (the demo assumes no LLM key).

Idempotent: every object is looked up by a natural key before being created,
re-running refreshes the catalog and the checks, and never duplicates a rule
or a worksheet.
"""

import os
import secrets
import time
from dataclasses import dataclass, field

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from apps.catalog.models import DsColumn, DsTable, QualityRule, TableRelation
from apps.catalog.quality_checks import run_datasource_checks, validate_rule
from apps.datasources.connectors import get_connector
from apps.datasources.models import DataSource, DBType
from apps.datasources.net_guard import BlockedTarget, validate_target_host
from apps.organizations.models import Organization, OrganizationMembership
from apps.sqldev.models import QueryExec, SourceRoutine
from apps.sqldev.preview import run_preview
from apps.sqldev.routines import scan_datasource_routines

from .models import Project, UserProjectRole

ORGANIZATION_SLUG = "sourceiq-demo"
ORGANIZATION_NAME = "SourceIQ Demo"
PROJECT_NAME = "AdventureWorks demo"
PROJECT_DESCRIPTION = (
    "Microsoft's AdventureWorks 2022 sample (OLTP) on SQL Server, read through a read-only login. "
    "Created by `manage.py seed_demo` — see docs/DEMO.md."
)
DATASOURCE_NAME = "AdventureWorks 2022 (SQL Server)"
DEFAULT_HOST = "adventureworks"
DEFAULT_PORT = 1433
DATABASE_NAME = "AdventureWorks2022"
READER_LOGIN = "sourceiq_reader"

# (schema, table, column, rule_type, params, severity, description)
QUALITY_RULES = (
    ("Person", "EmailAddress", "EmailAddress", QualityRule.RuleType.NOT_NULL, {}, QualityRule.Severity.ERROR,
     "Every e-mail address row carries an address."),
    ("Person", "EmailAddress", "EmailAddress", QualityRule.RuleType.LIKE, {"pattern": "%_@_%._%"},
     QualityRule.Severity.WARNING, "Looks like an e-mail address."),
    ("Sales", "SalesOrderDetail", "OrderQty", QualityRule.RuleType.RANGE, {"min": 1, "max": 100},
     QualityRule.Severity.WARNING, "Order lines between 1 and 100 units — larger ones are worth a look."),
    ("Sales", "SalesOrderHeader", "Status", QualityRule.RuleType.ACCEPTED_VALUES, {"values": [1, 2, 3, 4, 5, 6]},
     QualityRule.Severity.ERROR,
     "1 in process, 2 approved, 3 backordered, 4 rejected, 5 shipped, 6 cancelled."),
    ("Production", "Product", "ProductNumber", QualityRule.RuleType.UNIQUE, {}, QualityRule.Severity.ERROR,
     "A product number identifies one product."),
    ("Person", "Person", "MiddleName", QualityRule.RuleType.NOT_NULL, {}, QualityRule.Severity.INFO,
     "Expected to fail: most people in the sample have no middle name."),
    ("Sales", "SalesOrderHeader", None, QualityRule.RuleType.ROW_COUNT_MIN, {"min_rows": 1000},
     QualityRule.Severity.WARNING, "The order history is loaded."),
)

# Final worksheets: previewed against the source, then marked final — what a
# person would have done in SQL Studio. T-SQL, the datasource's own dialect.
WORKSHEETS = (
    (
        "Revenue by territory and year",
        """SELECT st.Name AS Territory,
       YEAR(soh.OrderDate) AS OrderYear,
       COUNT(DISTINCT soh.SalesOrderID) AS Orders,
       SUM(sod.LineTotal) AS Revenue
FROM Sales.SalesOrderHeader AS soh
JOIN Sales.SalesOrderDetail AS sod ON sod.SalesOrderID = soh.SalesOrderID
JOIN Sales.SalesTerritory AS st ON st.TerritoryID = soh.TerritoryID
GROUP BY st.Name, YEAR(soh.OrderDate)""",
    ),
    (
        "Top products by quantity sold",
        """SELECT TOP 20 p.ProductNumber,
       p.Name AS Product,
       pc.Name AS Category,
       SUM(sod.OrderQty) AS UnitsSold
FROM Sales.SalesOrderDetail AS sod
JOIN Production.Product AS p ON p.ProductID = sod.ProductID
LEFT JOIN Production.ProductSubcategory AS psc ON psc.ProductSubcategoryID = p.ProductSubcategoryID
LEFT JOIN Production.ProductCategory AS pc ON pc.ProductCategoryID = psc.ProductCategoryID
GROUP BY p.ProductNumber, p.Name, pc.Name
ORDER BY UnitsSold DESC""",
    ),
)


class DemoSeedError(Exception):
    """A step the rest of the seed cannot go on without."""


@dataclass
class SeedReport:
    username: str = ""
    generated_password: str | None = None
    project_id: int | None = None
    datasource_id: int | None = None
    steps: list = field(default_factory=list)  # (label, seconds, detail)

    def step(self, label, started, detail=""):
        self.steps.append((label, time.monotonic() - started, detail))


def is_production():
    return (os.environ.get("ENVIRONMENT") or "").strip().lower() == "production" or (
        os.environ.get("DJANGO_SETTINGS_MODULE") or ""
    ).endswith(".production")


def seed_demo(*, host=None, port=None, reader_password=None, username=None, user_password=None, log=print):
    report = SeedReport()
    reader_password = reader_password if reader_password is not None else os.environ.get("DEMO_MSSQL_READER_PASSWORD")
    if not reader_password:
        raise DemoSeedError("DEMO_MSSQL_READER_PASSWORD is not set — it is the read-only login's password (.env).")

    started = time.monotonic()
    host, port = _checked_target(host, port)
    user, project = _workspace(report, username, user_password)
    datasource = _datasource(project, user, host, port, reader_password)
    report.project_id, report.datasource_id = project.id, datasource.id
    report.step("workspace", started, f"user {user.username}, project #{project.id}, datasource #{datasource.id}")

    started = time.monotonic()
    connector = get_connector(datasource)
    ok, message = connector.test_connection()
    datasource.connection_status = DataSource.ConnectionStatus.OK if ok else DataSource.ConnectionStatus.FAILED
    datasource.save(update_fields=["connection_status", "updated_at"])
    if not ok:
        raise DemoSeedError(
            f"Cannot connect to {datasource.host}:{datasource.port} as {datasource.username}: {message}\n"
            "Is the demo database up and healthy? `docker compose --profile demo ps adventureworks`"
        )
    report.step("connection test", started, "ok")
    log(f"  connected to {datasource.host}:{datasource.port}/{datasource.database_name}")

    started = time.monotonic()
    tables = [(entry["schema_name"], name) for entry in connector.list_objects() for name in entry["tables"]]
    connector.introspect(tables=tables)
    datasource.last_sync_at = timezone.now()
    datasource.save(update_fields=["last_sync_at", "updated_at"])
    ds_tables = DsTable.objects.filter(datasource=datasource)
    relations = TableRelation.objects.filter(from_column__ds_table__datasource=datasource).count()
    report.step(
        "introspection",
        started,
        f"{ds_tables.count()} tables, {DsColumn.objects.filter(ds_table__datasource=datasource).count()} columns, "
        f"{relations} relations from declared foreign keys",
    )
    log(f"  introspected {ds_tables.count()} tables")

    started = time.monotonic()
    failures = []
    # A table that fails is tried once more at the end: on a SQL Server that
    # has just been restored, the first scans can time out while it warms up.
    pending = list(ds_tables.select_related("datasource__db_type").order_by("schema_name", "table_name"))
    for attempt in (1, 2):
        failed = []
        for ds_table in pending:
            try:
                connector.profile_table(ds_table)
            except Exception as exc:  # noqa: BLE001 — one table's failure is reported, the others still profiled
                failed.append((ds_table, exc))
        pending = [ds_table for ds_table, _ in failed]
        if not pending:
            break
    for ds_table, exc in failed:
        # The driver's message ends with the whole SQL statement: keep its first line.
        failures.append(f"{ds_table.schema_name}.{ds_table.table_name}: {str(exc).splitlines()[0]}")
    report.step(
        "profiling",
        started,
        f"{ds_tables.count() - len(failures)} tables profiled"
        + (f", {len(failures)} failed: " + "; ".join(failures) if failures else ""),
    )
    log(f"  profiled {ds_tables.count() - len(failures)} tables" + (f" ({len(failures)} failed)" if failures else ""))

    started = time.monotonic()
    scan = scan_datasource_routines(datasource)
    routines = SourceRoutine.objects.filter(datasource=datasource)
    traced = sum(1 for r in routines.filter(kind=SourceRoutine.Kind.VIEW) if (r.column_lineage or {}).get("columns"))
    report.step(
        "routines scan",
        started,
        f"{scan.status}: {routines.filter(kind='view').count()} views ({traced} with column lineage), "
        f"{routines.filter(kind='procedure').count()} procedures, {routines.filter(kind='function').count()} functions"
        + (f" — {scan.error}" if scan.error else ""),
    )
    log(f"  routines scan: {scan.status}, {scan.routine_count} routines")

    started = time.monotonic()
    created = _quality_rules(datasource, user)
    summary = run_datasource_checks(datasource, user=user)
    report.step("quality rules", started, f"{created} created, checks: {_summary_text(summary)}")
    log(f"  quality checks: {_summary_text(summary)}")

    started = time.monotonic()
    worksheet_notes = [_worksheet(project, datasource, user, title, sql) for title, sql in WORKSHEETS]
    report.step("worksheets", started, "; ".join(worksheet_notes))
    log("  worksheets: " + "; ".join(worksheet_notes))

    return report


def _summary_text(summary):
    if isinstance(summary, dict):
        return ", ".join(f"{key} {value}" for key, value in summary.items() if not isinstance(value, (list, dict)))
    return str(summary)


@transaction.atomic
def _workspace(report, username, user_password):
    User = get_user_model()
    username = username or os.environ.get("DEMO_USER_USERNAME") or "demo"
    user = User.objects.filter(username=username).first()
    if user is None:
        password = user_password or os.environ.get("DEMO_USER_PASSWORD") or ""
        if not password:
            password = secrets.token_urlsafe(12)
            report.generated_password = password
        user = User.objects.create_user(
            username=username,
            email=os.environ.get("DEMO_USER_EMAIL") or f"{username}@sourceiq.local",
            password=password,
            first_name="Demo",
            last_name="User",
        )
    report.username = user.username

    organization, _ = Organization.objects.get_or_create(slug=ORGANIZATION_SLUG, defaults={"name": ORGANIZATION_NAME})
    OrganizationMembership.objects.get_or_create(
        user=user, organization=organization, defaults={"role": OrganizationMembership.Role.OWNER}
    )
    project, _ = Project.objects.get_or_create(
        organization=organization,
        name=PROJECT_NAME,
        defaults={"owner": user, "description": PROJECT_DESCRIPTION, "status": Project.Status.ACTIVE},
    )
    UserProjectRole.objects.get_or_create(user=user, project=project, role=UserProjectRole.Role.OWNER)
    return user, project


def _checked_target(host, port):
    host = host or os.environ.get("DEMO_MSSQL_HOST") or DEFAULT_HOST
    port = int(port or DEFAULT_PORT)
    # The same host guard a datasource created through the API goes through
    # (`net_guard`): the demo database is on the compose network, a private
    # address, so it has to be declared like any on-premises database. The
    # seed writes through the ORM, so it applies the guard itself rather than
    # be the one way around it.
    try:
        validate_target_host(host, port)
    except BlockedTarget as exc:
        raise DemoSeedError(
            f"{exc}\nThe demo database is reached on the compose network: declare it with "
            f"DATASOURCES_ALLOWED_PRIVATE_HOSTS={host} in .env, then `docker compose up -d backend celery` "
            "(docs/DEMO.md). If the host does not resolve, the demo service is not running."
        ) from exc
    return host, port


def _datasource(project, user, host, port, reader_password):
    try:
        db_type = DBType.objects.get(code="mssql")
    except DBType.DoesNotExist as exc:
        raise DemoSeedError("The 'mssql' database type is missing — run `manage.py migrate` first.") from exc
    datasource, _ = DataSource.objects.update_or_create(
        project=project,
        name=DATASOURCE_NAME,
        defaults={
            "db_type": db_type,
            "host": host,
            "port": port,
            "database_name": DATABASE_NAME,
            "schema_name": None,
            "username": READER_LOGIN,
            # Re-applied on every run, so the datasource follows .env.
            "password_encrypted": reader_password,
            "description": "AdventureWorks 2022 OLTP sample — a fictitious bicycle manufacturer.",
            "description_source": DataSource.DescriptionSource.MANUAL,
            "created_by": user,
        },
    )
    return datasource


def _quality_rules(datasource, user):
    created = 0
    for schema, table_name, column_name, rule_type, params, severity, description in QUALITY_RULES:
        ds_table = DsTable.objects.filter(datasource=datasource, schema_name=schema, table_name=table_name).first()
        if ds_table is None:
            continue
        column = ds_table.columns.filter(name=column_name).first() if column_name else None
        if column_name and column is None:
            continue
        normalized = validate_rule(rule_type, params, ds_table, column, datasource.db_type.code)
        _, was_created = QualityRule.objects.get_or_create(
            ds_table=ds_table,
            column=column,
            rule_type=rule_type,
            params=normalized,
            defaults={"severity": severity, "description": description, "created_by": user},
        )
        created += was_created
    return created


def _worksheet(project, datasource, user, title, sql):
    query_exec = QueryExec.objects.filter(
        project=project, datasource=datasource, source_sql=sql, is_archived=False
    ).first()
    if query_exec is None:
        query_exec = QueryExec.objects.create(
            project=project, datasource=datasource, source_sql=sql, prompt=title, created_by=user
        )
    if query_exec.status == QueryExec.Status.FINAL:
        return f"{title}: already final"
    run_preview(query_exec)
    query_exec.refresh_from_db()
    # The same gate as the API's `finalize` action (SQL_DEV.md §5): only SQL
    # that has just been previewed successfully becomes final.
    if (
        query_exec.status == QueryExec.Status.GENERATED
        and not query_exec.execution_log
        and query_exec.last_previewed_sql == query_exec.source_sql
    ):
        query_exec.status = QueryExec.Status.FINAL
        query_exec.save()
        rows = (query_exec.preview_sample or {}).get("row_count")
        return f"{title}: final ({rows} preview rows)"
    return f"{title}: preview failed — {query_exec.execution_log}"
