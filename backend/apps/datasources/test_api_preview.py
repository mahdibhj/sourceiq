"""API datasources, step 4 (API_DATASOURCES.md): flattening JSON into
tables, the DuckDB sandbox, and the ephemeral preview end to end."""

import datetime
from unittest.mock import patch

import duckdb
from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase

from apps.catalog.models import DsColumn, DsTable
from apps.organizations.models import Organization
from apps.projects.models import Project

from .api import flatten, limits, sandbox
from .api.flatten import LayoutNode, extract_rows, infer_schema
from .api.http import ApiRequestError
from .connectors import UnsafeQueryError, build_select_top_n, run_read_only_query, validate_read_only_select
from .models import ApiConnection, ApiEndpoint, ApiTableBinding, DataSource, DBType
from .test_api_http import ApiHttpTestMixin

ORDERS = [
    {
        "id": 1,
        "createdAt": "2026-01-05T10:00:00Z",
        "customer": {"name": "Acme", "address": {"city": "Lyon", "geo": {"lat": 45.7}}},
        "tags": ["a", "b"],
        "lines": [{"sku": "X", "qty": 2, "taxes": [{"rate": 0.2}]}, {"sku": "Y", "qty": 1, "taxes": []}],
    },
    {"id": 2, "createdAt": "2026-01-06T11:30:00+02:00", "customer": {"name": "Bolt"}, "lines": []},
]


def columns_of(table):
    return {c.name: c for c in table.columns}


class NamingTests(SimpleTestCase):
    def test_keys_become_snake_case(self):
        self.assertEqual(flatten.normalize_segment("DocEntry"), "doc_entry")
        self.assertEqual(flatten.normalize_segment("@odata.etag"), "odata_etag")
        self.assertEqual(flatten.normalize_segment("HTTPStatus"), "http_status")
        self.assertEqual(flatten.normalize_segment("!!!"), "field")

    def test_leading_digit_is_prefixed(self):
        self.assertEqual(flatten.unique_name(["2fa"], {}, ("2fa",)), "f_2fa")

    def test_collision_gets_a_stable_hash_suffix(self):
        taken = {}
        first = flatten.unique_name(["Order ID"], taken, ("Order ID",))
        second = flatten.unique_name(["order_id"], taken, ("order_id",))
        self.assertEqual(first, "order_id")
        self.assertNotEqual(second, first)
        self.assertEqual(second, flatten.unique_name(["order_id"], {"order_id": "other"}, ("order_id",)))

    def test_long_names_fit_63_characters(self):
        name = flatten.unique_name(["x" * 100], {}, ("x" * 100,))
        self.assertLessEqual(len(name), 63)

    def test_child_table_name_keeps_the_parent_separator(self):
        self.assertEqual(flatten.child_table_name("orders__lines", ("Taxes",)), "orders__lines__taxes")


class InferSchemaTests(SimpleTestCase):
    def setUp(self):
        self.root = infer_schema(ORDERS, name="orders", primary_key=["id"])

    def test_nested_objects_become_columns(self):
        columns = columns_of(self.root)
        self.assertEqual(columns["customer__name"].path, ("customer", "name"))
        self.assertEqual(columns["customer__address__city"].data_type, "varchar")
        self.assertTrue(columns["customer__address__city"].nullable)  # absent from the second order

    def test_depth_limit_keeps_deeper_objects_as_json(self):
        # customer.address.geo is a 4th level: one json column, not more columns.
        self.assertEqual(columns_of(self.root)["customer__address__geo"].data_type, "json")

    def test_types(self):
        columns = columns_of(self.root)
        self.assertEqual(columns["id"].data_type, "bigint")
        self.assertEqual(columns["created_at"].data_type, "timestamp")
        self.assertEqual(columns["tags"].data_type, "json")  # array of scalars

    def test_arrays_of_objects_become_child_tables(self):
        lines = self.root.children[0]
        self.assertEqual(lines.name, "orders__lines")
        self.assertEqual(lines.array_path, ("lines",))
        self.assertEqual([c.name for c in lines.columns][:3], ["_row_key", "_parent_row_key", "_list_idx"])
        self.assertEqual(columns_of(lines)["qty"].data_type, "bigint")
        taxes = lines.children[0]
        self.assertEqual(taxes.name, "orders__lines__taxes")
        self.assertEqual(taxes.json_path, ("lines", "taxes"))
        self.assertEqual(columns_of(taxes)["rate"].data_type, "decimal")

    def test_primary_key(self):
        columns = columns_of(self.root)
        self.assertTrue(columns["id"].is_primary_key)
        self.assertFalse(columns["_row_key"].is_primary_key)
        no_key = infer_schema(ORDERS, name="orders")
        self.assertTrue(columns_of(no_key)["_row_key"].is_primary_key)

    def test_mixed_kinds_fall_back(self):
        root = infer_schema([{"v": 1}, {"v": "x"}, {"w": {"a": 1}}, {"w": 3}], name="t")
        self.assertEqual(columns_of(root)["v"].data_type, "varchar")
        self.assertEqual(columns_of(root)["w"].data_type, "json")

    def test_only_empty_arrays_stay_json(self):
        root = infer_schema([{"items": []}], name="t")
        self.assertEqual(root.children, [])
        self.assertEqual(columns_of(root)["items"].data_type, "json")

    def test_scalar_records_become_a_value_column(self):
        root = infer_schema(["a", "b"], name="codes")
        self.assertEqual(columns_of(root)["value"].data_type, "varchar")


class ExtractRowsTests(SimpleTestCase):
    def setUp(self):
        self.schema = infer_schema(ORDERS, name="orders", primary_key=["id"])
        self.tree = LayoutNode.from_schema(self.schema)

    def test_rows_and_keys(self):
        rows = extract_rows(ORDERS, self.tree, primary_key=["id"])
        orders, lines, taxes = rows["orders"], rows["orders__lines"], rows["orders__lines__taxes"]
        self.assertEqual([o["_row_key"] for o in orders], ["1", "2"])
        self.assertEqual(orders[0]["customer__address__city"], "Lyon")
        self.assertEqual([(l["_row_key"], l["_parent_row_key"], l["_list_idx"]) for l in lines], [("1/0", "1", 0), ("1/1", "1", 1)])
        self.assertEqual(taxes, [{"_row_key": "1/0/0", "_parent_row_key": "1/0", "_list_idx": 0, "rate": 0.2}])

    def test_without_a_primary_key_the_hash_is_stable(self):
        first = extract_rows(ORDERS, self.tree)["orders"][0]["_row_key"]
        again = extract_rows(list(reversed(ORDERS)), self.tree)["orders"][1]["_row_key"]
        self.assertEqual(first, again)
        self.assertEqual(len(first), 16)

    def test_only_wanted_tables_are_collected(self):
        rows = extract_rows(ORDERS, self.tree, primary_key=["id"], wanted={"orders__lines__taxes"})
        self.assertEqual(set(rows), {"orders__lines__taxes"})
        self.assertEqual(len(rows["orders__lines__taxes"]), 1)

    def test_a_field_the_catalog_does_not_know_is_ignored(self):
        records = [{**ORDERS[0], "brandNew": "x"}]
        self.assertNotIn("brand_new", extract_rows(records, self.tree)["orders"][0])


class SandboxTests(SimpleTestCase):
    def setUp(self):
        self.con = sandbox.open_sandbox()
        self.addCleanup(self.con.close)

    def assert_refused(self, sql):
        with self.assertRaises(duckdb.Error):
            self.con.execute(sql)

    def test_the_query_cannot_reach_outside(self):
        self.assert_refused("SELECT * FROM read_csv('/etc/passwd')")
        self.assert_refused("SELECT * FROM read_json('https://example.com/x.json')")
        self.assert_refused("ATTACH '/tmp/x.db' AS x")
        self.assert_refused("INSTALL httpfs")
        self.assert_refused("LOAD httpfs")
        self.assert_refused("COPY (SELECT 1) TO '/tmp/out.csv'")

    def test_the_configuration_is_locked(self):
        self.assert_refused("SET enable_external_access = true")
        self.assert_refused("SET memory_limit = '64GB'")

    def test_load_types_and_lenient_values(self):
        columns = [("id", "bigint"), ("at", "timestamp"), ("day", "date"), ("doc", "json"), ("amount", "decimal")]
        rows = [
            {"id": 1, "at": "2026-01-06T11:30:00+02:00", "day": "2026-01-06", "doc": {"a": [1]}, "amount": 9.5},
            {"id": "oops", "at": "not a date", "day": None},
        ]
        dropped = sandbox.load_table(self.con, "api", "t", columns, rows)
        self.assertEqual(dropped, 2)  # "oops" and "not a date" became NULL
        result = sandbox.run_query(self.con, 'SELECT * FROM api.t ORDER BY id NULLS LAST', 10, 5)
        self.assertEqual(
            result["rows"][0],
            [1, datetime.datetime(2026, 1, 6, 9, 30), datetime.date(2026, 1, 6), '{"a":[1]}', 9.5],
        )
        self.assertEqual(result["rows"][1][:2], [None, None])

    def test_row_cap(self):
        sandbox.load_table(self.con, "api", "t", [("n", "bigint")], [{"n": i} for i in range(5)])
        result = sandbox.run_query(self.con, "SELECT n FROM api.t", 3, 5)
        self.assertEqual((result["row_count"], result["truncated"]), (3, True))

    def test_a_long_query_is_interrupted(self):
        with self.assertRaises(sandbox.QueryTimeout):
            sandbox.run_query(self.con, "SELECT count(*) FROM range(100000000000) a", 10, 0.5)

    def test_extra_keywords_are_refused_up_front(self):
        with self.assertRaises(UnsafeQueryError):
            validate_read_only_select("SELECT 1 LIMIT 1", frozenset({"LIMIT"}))


class ApiPreviewTests(ApiHttpTestMixin, TestCase):
    """The whole §10.1 path: tables named in the query → fetch → flatten →
    DuckDB → result, against FakeApi."""

    def setUp(self):
        super().setUp()
        owner = User.objects.create_user(username="owner", password="pw123456789")
        org = Organization.objects.create(name="Acme", slug="acme")
        project = Project.objects.create(organization=org, name="W", owner=owner)
        self.datasource = DataSource.objects.create(
            project=project, db_type=DBType.objects.get(code="rest_api"), name="Shop", created_by=owner
        )
        ApiConnection.objects.create(datasource=self.datasource, base_url="https://api.example.com/v1")
        self.endpoint = ApiEndpoint.objects.create(
            datasource=self.datasource, name="orders", group="api", path="/orders", records_path="data", primary_key=["id"]
        )
        self.catalogue(infer_schema(ORDERS, name="orders", primary_key=["id"]))
        self.api.add("GET", "https://api.example.com/v1/orders", json_body={"data": ORDERS})

    def catalogue(self, schema, parent=None, endpoint=None):
        """What introspection (step 5) will write: tables, columns, bindings."""
        endpoint = endpoint or self.endpoint
        table = DsTable.objects.create(datasource=self.datasource, schema_name=endpoint.group, table_name=schema.name)
        for position, column in enumerate(schema.columns):
            DsColumn.objects.create(
                ds_table=table, name=column.name, data_type=column.data_type, ordinal_position=position,
                is_nullable=column.nullable, is_primary_key=column.is_primary_key,
            )
        binding = ApiTableBinding.objects.create(
            ds_table=table, endpoint=endpoint, json_path=".".join(schema.json_path), parent=parent, layout=schema.layout()
        )
        for child in schema.children:
            self.catalogue(child, parent=binding, endpoint=endpoint)

    def test_join_between_a_table_and_its_child(self):
        result = run_read_only_query(
            self.datasource,
            "SELECT o.id, o.customer__name, count(l._row_key) AS n, sum(l.qty) AS qty "
            "FROM api.orders o LEFT JOIN api.orders__lines l ON l._parent_row_key = o._row_key "
            "GROUP BY ALL ORDER BY o.id",
        )
        self.assertEqual(result["columns"], ["id", "customer__name", "n", "qty"])
        self.assertEqual(result["rows"], [[1, "Acme", 2, 3], [2, "Bolt", 0, None]])
        sample = result["source_sample"]
        self.assertEqual(sample["tables"]["api.orders"], {"records": 2, "complete": True})
        self.assertEqual(sample["tables"]["api.orders__lines"], {"records": 2, "complete": True})
        self.assertEqual(sample["requests"], 1)  # the child came from the same response

    def test_timestamps_come_back_in_utc_and_json_safe(self):
        result = run_read_only_query(self.datasource, "SELECT created_at FROM api.orders ORDER BY id")
        self.assertEqual([r[0] for r in result["rows"]], ["2026-01-05T10:00:00", "2026-01-06T09:30:00"])

    def test_only_named_tables_are_loaded(self):
        result = run_read_only_query(self.datasource, "SELECT count(*) FROM api.orders")
        self.assertEqual(set(result["source_sample"]["tables"]), {"api.orders"})

    def test_no_known_table_named(self):
        with self.assertRaisesMessage(ApiRequestError, "None of this datasource's catalogued tables"):
            run_read_only_query(self.datasource, "SELECT 1")
        self.assertEqual(self.api.calls, [])

    def test_the_sandbox_holds_through_the_connector(self):
        with self.assertRaises(duckdb.Error):
            run_read_only_query(self.datasource, "SELECT * FROM api.orders, read_csv('/etc/passwd')")

    def test_duckdb_keywords_are_refused_before_fetching(self):
        with self.assertRaises(UnsafeQueryError):
            run_read_only_query(self.datasource, "SELECT * FROM api.orders; ATTACH 'x.db'")
        self.assertEqual(self.api.calls, [])

    def test_a_disabled_endpoint_is_not_fetched(self):
        self.endpoint.is_active = False
        self.endpoint.save()
        with self.assertRaisesMessage(ApiRequestError, "disabled"):
            run_read_only_query(self.datasource, "SELECT * FROM api.orders")

    def test_row_cap_applies(self):
        result = run_read_only_query(self.datasource, "SELECT * FROM api.orders", row_limit=1)
        self.assertEqual((result["row_count"], result["truncated"]), (1, True))

    def test_values_the_column_type_refuses_are_reported(self):
        self.api.routes.clear()
        self.api.add("GET", "https://api.example.com/v1/orders", json_body={"data": [{**ORDERS[0], "id": "not-a-number"}]})
        result = run_read_only_query(self.datasource, "SELECT id FROM api.orders")
        self.assertEqual(result["rows"], [[None]])
        self.assertEqual(result["source_sample"]["tables"]["api.orders"]["values_dropped"], 1)

    def test_quick_preview_reads_only_what_its_rows_need(self):
        odata = DBType.objects.get(code="odata")
        self.datasource.db_type = odata
        self.datasource.save()
        self.endpoint.path, self.endpoint.records_path, self.endpoint.pagination = "Orders", "", {"type": "odata"}
        self.endpoint.save()
        self.api.add("GET", "https://api.example.com/v1/Orders", json_body={"value": ORDERS})

        sql = build_select_top_n(self.datasource, "api", "orders", 100)
        self.assertEqual(sql, 'SELECT * FROM "api"."orders" LIMIT 100')
        run_read_only_query(self.datasource, sql)
        self.assertEqual(self.api.calls[-1].params["$top"], "101")

        run_read_only_query(self.datasource, "SELECT * FROM api.orders WHERE id > 0")
        self.assertEqual(self.api.calls[-1].params["$top"], str(limits.PREVIEW_SAMPLE_RECORDS + 1))

    def test_the_query_gets_what_the_fetch_left_of_the_budget(self):
        received = {}

        def fake_run(con, sql, row_limit, timeout_seconds):
            received["timeout"] = timeout_seconds
            return {"columns": [], "rows": [], "row_count": 0, "truncated": False}

        with patch("apps.datasources.api.sandbox.run_query", side_effect=fake_run):
            run_read_only_query(self.datasource, "SELECT * FROM api.orders", timeout_seconds=7)
        self.assertLess(received["timeout"], 7)
        self.assertGreater(received["timeout"], 0)
