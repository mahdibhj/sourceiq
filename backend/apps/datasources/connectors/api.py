"""Connectors for API datasources — REST and OData (API_DATASOURCES.md).

Connecting and testing (step 3); the read-only query runner — an ephemeral
in-memory DuckDB over freshly fetched, flattened records (step 4); listing,
introspecting and profiling (step 5, `api/introspection.py`,
`api/profiling.py`). The heavier modules are imported inside the methods:
they pull in `catalog` and DuckDB, and this module is imported while Django
is still loading apps.
"""

import re
import time
from collections import defaultdict

from ..api import limits
from ..api.fetch import fetch_records
from ..api.flatten import extract_rows, layout_tree
from ..api.http import ApiClient, ApiRequestError
from .base import Connector, Dialect

# `build_select_top_n`'s own output — recognised so that a quick preview
# fetches the records it needs for its N rows, not a full preview sample (§10.4).
_TOP_N_QUERY = re.compile(r'^SELECT \* FROM "(?:[^"]|"")+"\."(?:[^"]|"")+" LIMIT (\d+)$')

# The EDMX root and, for OData v1–v3, the DataServices element that carries
# the protocol version. Read with a regex over the head of the document on
# purpose: this needs two attributes, not a parse, and a regex expands no
# entity — no XML parser (and so no XXE surface) is involved until discovery
# (step 6) really parses $metadata, with defusedxml.
_EDMX_VERSION = re.compile(r"<(?:[\w.-]+:)?Edmx\b[^>]*?\bVersion\s*=\s*[\"']([^\"']+)[\"']", re.IGNORECASE)
_DATA_SERVICE_VERSION = re.compile(r"\bDataServiceVersion\s*=\s*[\"']([^\"']+)[\"']", re.IGNORECASE)
_METADATA_HEAD_CHARS = 8192


def detect_odata_version(metadata):
    """"4" or "2" from a $metadata document, or ApiRequestError. OData v4
    declares `Edmx Version="4.0"`; v1–v3 declare `Version="1.0"` and put the
    protocol version on DataServices. v3 is refused: its JSON is neither v2's
    verbose form nor v4's (API_DATASOURCES.md)."""
    head = (metadata or "")[:_METADATA_HEAD_CHARS]
    match = _EDMX_VERSION.search(head)
    if not match:
        raise ApiRequestError("This URL doesn't serve OData metadata ($metadata isn't an EDMX document).")
    if match.group(1).startswith("4"):
        return "4"
    service = _DATA_SERVICE_VERSION.search(head)
    service_version = service.group(1) if service else "1.0"
    if service_version.startswith(("1", "2")):
        return "2"
    raise ApiRequestError(f"OData v{service_version.split('.')[0]} isn't supported — only v2 and v4 are.")


class ApiConnector(Connector):
    is_odata = False
    sql_dialect = "duckdb"

    @property
    def extra_disallowed_keywords(self):
        from ..api.sandbox import DISALLOWED_KEYWORDS

        return DISALLOWED_KEYWORDS

    @property
    def dialect(self):
        # SQL Dev still reads db_type until step 7 (§11.1) switches it here.
        return Dialect(code="duckdb", label="DuckDB (flattened API data)")

    def client(self, **kwargs):
        return ApiClient(self.datasource.api_connection, **kwargs)

    # --- catalog (§6, §7, §9) -------------------------------------------------

    def list_objects(self):
        from ..api.introspection import list_endpoints

        return list_endpoints(self.datasource)

    def introspect(self, tables=None):
        from ..api.introspection import introspect

        introspect(self, tables)

    def profile_table(self, ds_table):
        from ..api.profiling import profile

        profile(self, ds_table)

    def build_select_top_n(self, schema_name, table_name, n):
        schema = schema_name.replace('"', '""')
        table = table_name.replace('"', '""')
        return f'SELECT * FROM "{schema}"."{table}" LIMIT {n}'

    # --- the ephemeral preview (§10.1) -----------------------------------------

    def _execute_read_only(self, sql, row_limit, timeout_seconds):
        from ..api.sandbox import load_table, open_sandbox, run_query

        started = time.monotonic()
        tables = self._tables_named_in(sql)
        sample_size = self._sample_size(sql)
        report = {"tables": {}}

        with self.client(budget_seconds=timeout_seconds) as client:
            loads = []
            for endpoint, bindings in self._by_endpoint(tables).items():
                if not endpoint.is_active:
                    raise ApiRequestError(f"The endpoint '{endpoint.name}' is disabled.")
                fetched = fetch_records(client, endpoint, sample_size, is_odata=self.is_odata)
                wanted = {b.id for b in bindings}
                rows = extract_rows(
                    fetched.records, layout_tree(endpoint), primary_key=endpoint.primary_key or (), wanted=wanted
                )
                for binding in bindings:
                    loads.append((binding.ds_table, rows[binding.id], fetched.complete))
            stats = client.stats.as_dict()

        con = open_sandbox()
        try:
            for ds_table, rows, complete in loads:
                columns = list(ds_table.columns.order_by("ordinal_position").values_list("name", "data_type"))
                dropped = load_table(con, ds_table.schema_name, ds_table.table_name, columns, rows)
                entry = {"records": len(rows), "complete": complete}
                if dropped:
                    entry["values_dropped"] = dropped
                report["tables"][f"{ds_table.schema_name}.{ds_table.table_name}"] = entry
            result = run_query(con, sql, row_limit, timeout_seconds - (time.monotonic() - started))
        finally:
            con.close()

        report.update(requests=stats["requests"], elapsed_ms=int((time.monotonic() - started) * 1000))
        result["source_sample"] = report
        return result

    def _tables_named_in(self, sql):
        """Every catalogued table whose name appears as a word in the query —
        a superset on purpose: loading one table too many costs a request,
        missing one produces an error nobody could understand (§10.1)."""
        from apps.catalog.models import DsTable

        candidates = DsTable.objects.filter(datasource=self.datasource, api_binding__isnull=False).select_related(
            "api_binding__endpoint"
        )
        named = [t for t in candidates if re.search(rf"(?<![\w$]){re.escape(t.table_name)}(?![\w$])", sql, re.IGNORECASE)]
        if not named:
            raise ApiRequestError("None of this datasource's catalogued tables is named in the query.")
        return named

    @staticmethod
    def _by_endpoint(tables):
        grouped = defaultdict(list)
        for table in tables:
            grouped[table.api_binding.endpoint].append(table.api_binding)
        return grouped

    @staticmethod
    def _sample_size(sql):
        match = _TOP_N_QUERY.match(sql.strip())
        if match:
            return min(int(match.group(1)), limits.PREVIEW_SAMPLE_RECORDS)
        return limits.PREVIEW_SAMPLE_RECORDS

    def test_connection(self):
        try:
            with self.client() as client:
                self._probe(client)
        except ApiRequestError as exc:
            return False, str(exc)
        return True, ""

    def _probe(self, client):
        raise NotImplementedError


class RestApiConnector(ApiConnector):
    def _probe(self, client):
        # Any 2xx is enough: a health path may answer text, HTML or nothing.
        client.get(self.datasource.api_connection.health_path or "")


class ODataConnector(ApiConnector):
    is_odata = True

    def _probe(self, client):
        response = client.get("$metadata", headers={"Accept": "application/xml"})
        version = detect_odata_version(response.text)
        connection = self.datasource.api_connection
        # Detected, never typed in (§3.3) — and only stored for a saved
        # connection: the ad hoc test's is thrown away.
        if connection.pk and connection.odata_version != version:
            connection.odata_version = version
            connection.save(update_fields=["odata_version", "updated_at"])

