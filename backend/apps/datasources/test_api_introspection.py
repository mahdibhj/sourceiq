"""API datasources, step 5 (API_DATASOURCES.md): OData
$metadata parsing, introspection into the catalog, profiling — and what the
catalog does with API tables (the picker's sync, the Narrator's prompt)."""

from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from rest_framework import status
from rest_framework.test import APITestCase

from apps.catalog.introspection import get_schema_preview, introspect_datasource
from apps.catalog.models import DsColumn, DsTable, TableRelation
from apps.catalog.narration import _is_fully_null, _sample_basis_note
from apps.catalog.profiling import profile_table
from apps.organizations.models import Organization, OrganizationMembership
from apps.projects.models import Project, UserProjectRole

from .api import odata, sandbox
from .api.http import ApiRequestError
from .connectors import run_read_only_query
from .models import ApiConnection, ApiEndpoint, ApiTableBinding, DataExposure, DataSource, DBType
from .test_api_http import ApiHttpTestMixin
from .test_api_preview import ORDERS

V4_METADATA = """<?xml version="1.0" encoding="utf-8"?>
<edmx:Edmx Version="4.0" xmlns:edmx="http://docs.oasis-open.org/odata/ns/edmx">
  <edmx:DataServices>
    <Schema Namespace="Shop.Model" Alias="Self" xmlns="http://docs.oasis-open.org/odata/ns/edm">
      <EntityType Name="Order">
        <Key><PropertyRef Name="OrderID"/></Key>
        <Property Name="OrderID" Type="Edm.Int32" Nullable="false"/>
        <Property Name="CustomerID" Type="Edm.String"/>
        <Property Name="OrderDate" Type="Edm.DateTimeOffset"/>
        <Property Name="Photo" Type="Edm.Stream"/>
        <Property Name="ShipAddress" Type="Self.Address"/>
        <Property Name="Lines" Type="Collection(Self.Line)"/>
        <Property Name="Tags" Type="Collection(Edm.String)"/>
        <NavigationProperty Name="Customer" Type="Shop.Model.Customer">
          <ReferentialConstraint Property="CustomerID" ReferencedProperty="CustomerID"/>
        </NavigationProperty>
      </EntityType>
      <EntityType Name="SpecialOrder" BaseType="Self.Order">
        <Property Name="Priority" Type="Edm.Byte"/>
      </EntityType>
      <EntityType Name="Customer">
        <Key><PropertyRef Name="CustomerID"/></Key>
        <Property Name="CustomerID" Type="Edm.String" Nullable="false"/>
        <Property Name="Name" Type="Edm.String"/>
      </EntityType>
      <ComplexType Name="Address">
        <Property Name="City" Type="Edm.String"/>
        <Property Name="Geo" Type="Self.Geo"/>
      </ComplexType>
      <ComplexType Name="Geo"><Property Name="Lat" Type="Edm.Double"/></ComplexType>
      <ComplexType Name="Line">
        <Property Name="Sku" Type="Edm.String"/>
        <Property Name="Qty" Type="Edm.Int32"/>
      </ComplexType>
      <EntityContainer Name="Container">
        <EntitySet Name="Orders" EntityType="Self.Order"/>
        <EntitySet Name="SpecialOrders" EntityType="Self.SpecialOrder"/>
        <EntitySet Name="Customers" EntityType="Self.Customer"/>
      </EntityContainer>
    </Schema>
  </edmx:DataServices>
</edmx:Edmx>"""

V2_METADATA = """<edmx:Edmx Version="1.0" xmlns:edmx="http://schemas.microsoft.com/ado/2007/06/edmx">
  <edmx:DataServices m:DataServiceVersion="2.0" xmlns:m="http://schemas.microsoft.com/ado/2007/08/dataservices/metadata">
    <Schema Namespace="NW" xmlns="http://schemas.microsoft.com/ado/2008/09/edm">
      <EntityType Name="Product">
        <Key><PropertyRef Name="ProductID"/></Key>
        <Property Name="ProductID" Type="Edm.Int32" Nullable="false"/>
        <Property Name="CategoryID" Type="Edm.Int32"/>
      </EntityType>
      <EntityType Name="Category">
        <Key><PropertyRef Name="CategoryID"/></Key>
        <Property Name="CategoryID" Type="Edm.Int32" Nullable="false"/>
      </EntityType>
      <Association Name="Product_Category">
        <End Role="Category" Type="NW.Category" Multiplicity="0..1"/>
        <End Role="Product" Type="NW.Product" Multiplicity="*"/>
        <ReferentialConstraint>
          <Principal Role="Category"><PropertyRef Name="CategoryID"/></Principal>
          <Dependent Role="Product"><PropertyRef Name="CategoryID"/></Dependent>
        </ReferentialConstraint>
      </Association>
      <EntityContainer Name="NWEntities" m:IsDefaultEntityContainer="true">
        <EntitySet Name="Products" EntityType="NW.Product"/>
        <EntitySet Name="Categories" EntityType="NW.Category"/>
      </EntityContainer>
    </Schema>
  </edmx:DataServices>
</edmx:Edmx>"""


def by_name(table):
    return {c.name: c for c in table.columns}


class ODataMetadataTests(SimpleTestCase):
    def setUp(self):
        self.metadata = odata.parse_metadata(V4_METADATA)

    def test_entity_sets_and_aliases_resolve(self):
        self.assertEqual(self.metadata.entity_sets["Orders"], "Shop.Model.Order")
        self.assertEqual(self.metadata.container_name, "Container")

    def test_order_table(self):
        table, key = odata.table_schema(self.metadata, "Shop.Model.Order", name="orders")
        columns = by_name(table)
        self.assertEqual(key, ["OrderID"])
        self.assertTrue(columns["order_id"].is_primary_key)
        self.assertEqual((columns["order_id"].data_type, columns["order_id"].nullable), ("bigint", False))
        self.assertEqual(columns["order_date"].data_type, "timestamp")
        self.assertNotIn("photo", columns)  # Edm.Stream has no column
        self.assertEqual(columns["ship_address__city"].path, ("ShipAddress", "City"))
        self.assertEqual(columns["ship_address__geo__lat"].data_type, "decimal")
        self.assertEqual(columns["tags"].data_type, "json")
        lines = table.children[0]
        self.assertEqual((lines.name, lines.array_path), ("orders__lines", ("Lines",)))
        self.assertEqual(by_name(lines)["qty"].data_type, "bigint")

    def test_inherited_properties_and_key(self):
        table, key = odata.table_schema(self.metadata, "Shop.Model.SpecialOrder", name="special_orders")
        self.assertEqual(key, ["OrderID"])
        self.assertIn("order_id", by_name(table))
        self.assertIn("priority", by_name(table))

    def test_v4_referential_constraint(self):
        relation = self.metadata.relations[0]
        self.assertEqual(
            (relation.dependent_type, relation.dependent_props, relation.principal_type, relation.principal_props),
            ("Shop.Model.Order", ["CustomerID"], "Shop.Model.Customer", ["CustomerID"]),
        )

    def test_v2_association(self):
        relation = odata.parse_metadata(V2_METADATA).relations[0]
        self.assertEqual((relation.dependent_type, relation.principal_type), ("NW.Product", "NW.Category"))

    def test_entity_expansion_is_refused(self):
        bomb = '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;">]><x>&b;</x>'
        with self.assertRaises(ApiRequestError):
            odata.parse_metadata(bomb)

    def test_external_entity_is_refused(self):
        xxe = '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]><x>&e;</x>'
        with self.assertRaises(ApiRequestError):
            odata.parse_metadata(xxe)

    def test_unknown_entity_set(self):
        endpoint = ApiEndpoint(path="Nope", odata_entity_type="")
        with self.assertRaisesMessage(ApiRequestError, "'Nope' isn't an entity set"):
            odata.entity_type_for(self.metadata, endpoint)


class ODataValueNormalizationTests(SimpleTestCase):
    def test_v2_values_load_into_typed_columns(self):
        con = sandbox.open_sandbox()
        self.addCleanup(con.close)
        rows = [{"ts": "/Date(1700000000000)/", "t": "PT13H20M5S", "n": "12", "d": "12.50"}]
        columns = [("ts", "timestamp"), ("t", "time"), ("n", "bigint"), ("d", "decimal")]
        self.assertEqual(sandbox.load_table(con, "x", "t", columns, rows), 0)
        result = sandbox.run_query(con, "SELECT ts::VARCHAR, t::VARCHAR, n, d FROM x.t", 5, 5)
        self.assertEqual(result["rows"][0], ["2023-11-14 22:13:20", "13:20:05", 12, 12.5])


class ApiCatalogTestMixin(ApiHttpTestMixin):
    def setUp(self):
        super().setUp()
        self.owner = User.objects.create_user(username="owner", password="pw123456789")
        org = Organization.objects.create(name="Acme", slug="acme")
        OrganizationMembership.objects.create(user=self.owner, organization=org, role=OrganizationMembership.Role.OWNER)
        self.project = Project.objects.create(
            organization=org, name="W", owner=self.owner
        )
        UserProjectRole.objects.create(user=self.owner, project=self.project, role=UserProjectRole.Role.OWNER)

    def api_datasource(self, code, **fields):
        datasource = DataSource.objects.create(
            project=self.project, db_type=DBType.objects.get(code=code), name=code, created_by=self.owner, **fields
        )
        ApiConnection.objects.create(datasource=datasource, base_url="https://api.example.com/v1")
        return datasource


class RestIntrospectionTests(ApiCatalogTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.datasource = self.api_datasource("rest_api")
        self.endpoint = ApiEndpoint.objects.create(
            datasource=self.datasource, name="orders", path="/orders", records_path="data", primary_key=["id"]
        )
        self.api.add("GET", "https://api.example.com/v1/orders", json_body={"data": ORDERS})

    def test_picker_lists_active_endpoints(self):
        ApiEndpoint.objects.create(datasource=self.datasource, name="retired", path="/old", is_active=False)
        self.assertEqual(get_schema_preview(self.datasource), [{"schema_name": "api", "tables": ["orders"]}])

    def test_introspection_writes_tables_columns_bindings_and_relations(self):
        introspect_datasource(self.datasource, tables=[("api", "orders")])
        names = set(DsTable.objects.filter(datasource=self.datasource).values_list("table_name", flat=True))
        self.assertEqual(names, {"orders", "orders__lines", "orders__lines__taxes"})

        orders = DsTable.objects.get(table_name="orders")
        self.assertTrue(orders.columns.get(name="id").is_primary_key)
        self.assertEqual(orders.api_binding.layout["columns"]["customer__name"], ["customer", "name"])

        lines = DsTable.objects.get(table_name="orders__lines")
        self.assertEqual(lines.api_binding.parent, orders.api_binding)
        relation = TableRelation.objects.get(from_column__ds_table=lines)
        self.assertEqual((relation.from_column.name, relation.to_column.ds_table, relation.to_column.name),
                         ("_parent_row_key", orders, "_row_key"))

        # And the catalog it wrote is exactly what the preview reads.
        result = run_read_only_query(self.datasource, "SELECT count(*) FROM api.orders__lines")
        self.assertEqual(result["rows"], [[2]])

    def test_reintrospection_keeps_documentation_and_unseen_columns(self):
        introspect_datasource(self.datasource)
        orders = DsTable.objects.get(table_name="orders")
        orders.description = "One row per customer order."
        orders.save()

        self.api.routes.clear()
        self.api.add("GET", "https://api.example.com/v1/orders", json_body={"data": [{"id": 3, "total": 9.5}]})
        introspect_datasource(self.datasource)

        orders.refresh_from_db()
        self.assertEqual(orders.description, "One row per customer order.")
        columns = set(orders.columns.values_list("name", flat=True))
        self.assertTrue({"customer__name", "total"} <= columns)  # a sparse field isn't a deleted field
        self.assertIn("customer__name", orders.api_binding.layout["columns"])

    def test_a_table_name_two_endpoints_claim_is_refused(self):
        introspect_datasource(self.datasource)
        ApiEndpoint.objects.create(datasource=self.datasource, name="orders__lines", path="/lines")
        self.api.add("GET", "https://api.example.com/v1/lines", json_body=[{"x": 1}])
        with self.assertRaisesMessage(ApiRequestError, "already comes from endpoint 'orders'"):
            introspect_datasource(self.datasource, tables=[("api", "orders__lines")])


class ODataIntrospectionTests(ApiCatalogTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.datasource = self.api_datasource("odata")
        self.orders = ApiEndpoint.objects.create(datasource=self.datasource, name="orders", group="odata", path="Orders", pagination={"type": "odata"})
        ApiEndpoint.objects.create(datasource=self.datasource, name="customers", group="odata", path="Customers", pagination={"type": "odata"})
        self.api.add("GET", "https://api.example.com/v1/$metadata", text=V4_METADATA)

    def test_schema_comes_from_metadata_without_reading_a_record(self):
        introspect_datasource(self.datasource)
        self.assertEqual({c.path for c in self.api.calls}, {"/v1/$metadata"})

        self.orders.refresh_from_db()
        self.assertEqual((self.orders.odata_entity_type, self.orders.primary_key), ("Shop.Model.Order", ["OrderID"]))
        orders = DsTable.objects.get(table_name="orders")
        self.assertFalse(orders.columns.get(name="order_id").is_nullable)
        self.assertTrue(DsTable.objects.filter(table_name="orders__lines").exists())

    def test_declared_foreign_key_becomes_a_relation(self):
        introspect_datasource(self.datasource)
        relation = TableRelation.objects.get(from_column__name="customer_id")
        self.assertEqual(relation.from_column.ds_table.table_name, "orders")
        self.assertEqual((relation.to_column.ds_table.table_name, relation.to_column.name), ("customers", "customer_id"))


class ProfilingTests(ApiCatalogTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.datasource = self.api_datasource("rest_api")
        self.endpoint = ApiEndpoint.objects.create(
            datasource=self.datasource, name="orders", path="/orders", records_path="data", primary_key=["id"]
        )
        self.api.add("GET", "https://api.example.com/v1/orders", json_body={"data": ORDERS})
        introspect_datasource(self.datasource)
        self.orders = DsTable.objects.get(table_name="orders")
        self.api.calls.clear()

    def test_statistics_on_a_complete_sample(self):
        profile_table(self.orders)
        self.orders.refresh_from_db()
        self.assertEqual(self.orders.row_count, 2)
        self.assertEqual(self.orders.profiling_data["sample_basis"], {"records": 2, "complete": True})
        self.assertEqual(len(self.orders.profiling_data["sample_rows"]), 2)

        city = self.orders.columns.get(name="customer__address__city").profiling_stats
        self.assertEqual((city["null_count"], city["distinct_count"], city["distinct_values"].count("Lyon")), (1, 1, 1))
        created = self.orders.columns.get(name="created_at").profiling_stats
        self.assertEqual(created["min"], "2026-01-05T10:00:00")
        self.assertNotIn("min", self.orders.columns.get(name="tags").profiling_stats)  # json: no min/max

    def test_child_table(self):
        lines = DsTable.objects.get(table_name="orders__lines")
        profile_table(lines)
        lines.refresh_from_db()
        self.assertEqual(lines.row_count, 2)
        self.assertEqual(lines.columns.get(name="qty").profiling_stats["max"], 2)

    def test_metadata_only_reads_nothing(self):
        self.datasource.llm_data_exposure = DataExposure.METADATA_ONLY
        self.datasource.save()
        self.orders = DsTable.objects.select_related("datasource").get(pk=self.orders.pk)
        profile_table(self.orders)
        self.orders.refresh_from_db()
        self.assertEqual(self.api.calls, [])
        self.assertEqual((self.orders.row_count, self.orders.profiling_data), (None, {}))

    def test_incomplete_sample_uses_the_announced_total(self):
        self.endpoint.total_path = "meta.total"
        self.endpoint.save()
        self.api.routes.clear()
        self.api.add("GET", "https://api.example.com/v1/orders", json_body={"data": ORDERS, "meta": {"total": 1234}})
        with patch("apps.datasources.api.limits.PROFILING_SAMPLE_RECORDS", 1):
            profile_table(self.orders)
        self.orders.refresh_from_db()
        self.assertEqual(self.orders.row_count, 1234)
        self.assertEqual(self.orders.profiling_data["sample_basis"], {"records": 1, "complete": False})

    def test_narrator_is_told_about_the_sample(self):
        self.orders.row_count = 1234
        self.orders.profiling_data = {"sample_basis": {"records": 2, "complete": False}}
        self.assertIn("sample of 2 records", _sample_basis_note(self.orders))
        column = DsColumn(profiling_stats={"null_count": 2})
        self.assertTrue(_is_fully_null(column, self.orders))  # 2 nulls out of 2 sampled, not out of 1234


class ODataProfilingTests(ApiCatalogTestMixin, TestCase):
    def test_metadata_only_counts_without_reading(self):
        datasource = self.api_datasource("odata", llm_data_exposure=DataExposure.METADATA_ONLY)
        ApiEndpoint.objects.create(datasource=datasource, name="orders", group="odata", path="Orders", pagination={"type": "odata"})
        self.api.add("GET", "https://api.example.com/v1/$metadata", text=V4_METADATA)
        self.api.add("GET", "https://api.example.com/v1/Orders/$count", text="4321")
        introspect_datasource(datasource)
        orders = DsTable.objects.get(table_name="orders")
        profile_table(orders)
        orders.refresh_from_db()
        self.assertEqual(orders.row_count, 4321)
        self.assertEqual({c.path for c in self.api.calls}, {"/v1/$metadata", "/v1/Orders/$count"})


class CatalogApiSourceTests(ApiCatalogTestMixin, APITestCase):
    """The catalog tells where an API table comes from, so the tree can mark
    child tables and the detail can name the endpoint (API_DATASOURCES.md)."""

    def test_tables_carry_their_api_source(self):
        datasource = self.api_datasource("rest_api")
        endpoint = ApiEndpoint.objects.create(datasource=datasource, name="orders", path="/orders")
        root = DsTable.objects.create(datasource=datasource, schema_name="api", table_name="orders")
        child = DsTable.objects.create(datasource=datasource, schema_name="api", table_name="orders__lines")
        root_binding = ApiTableBinding.objects.create(ds_table=root, endpoint=endpoint)
        ApiTableBinding.objects.create(ds_table=child, endpoint=endpoint, parent=root_binding, json_path="lines")

        login = self.client.post("/api/v1/auth/login/", {"username": "owner", "password": "pw123456789"})
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")
        listed = self.client.get(f"/api/v1/datasources/{datasource.id}/tables/").data
        rows = {t["table_name"]: t for t in (listed["results"] if isinstance(listed, dict) else listed)}
        self.assertEqual(rows["orders"]["api_source"], {"endpoint": "orders", "path": "/orders", "json_path": "", "parent": None})
        self.assertEqual(rows["orders__lines"]["api_source"]["parent"], "api.orders")

        detail = self.client.get(f"/api/v1/tables/{child.id}/").data
        self.assertEqual(detail["api_source"]["json_path"], "lines")


class IntrospectPickerSyncTests(ApiCatalogTestMixin, APITestCase):
    """The picker lists endpoints; submitting one must not delete the child
    tables it produced — nor the documentation written on them."""

    def test_child_tables_survive_a_resubmission(self):
        datasource = self.api_datasource("rest_api")
        endpoint = ApiEndpoint.objects.create(datasource=datasource, name="orders", path="/orders")
        root = DsTable.objects.create(datasource=datasource, schema_name="api", table_name="orders")
        child = DsTable.objects.create(datasource=datasource, schema_name="api", table_name="orders__lines")
        stale = DsTable.objects.create(datasource=datasource, schema_name="api", table_name="retired")
        root_binding = ApiTableBinding.objects.create(ds_table=root, endpoint=endpoint)
        ApiTableBinding.objects.create(ds_table=child, endpoint=endpoint, parent=root_binding, json_path="lines")

        login = self.client.post("/api/v1/auth/login/", {"username": "owner", "password": "pw123456789"})
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")
        with patch("apps.catalog.views.introspect_datasource_task.delay"):
            response = self.client.post(
                f"/api/v1/datasources/{datasource.id}/introspect/",
                {"tables": [{"schema_name": "api", "table_name": "orders"}]},
                format="json",
            )
        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(response.data["deleted_count"], 1)
        self.assertTrue(DsTable.objects.filter(pk=child.pk).exists())
        self.assertFalse(DsTable.objects.filter(pk=stale.pk).exists())
