"""Origin systems — capture, matching, import, permissions."""

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APITestCase

from apps.catalog.models import DsColumn, DsTable
from apps.datasources.models import DataSource, DBType
from apps.organizations.models import Organization, OrganizationMembership
from apps.projects.models import Project, UserProjectRole

from .models import OriginSystem
from .services import LOW_MATCH_THRESHOLD, import_documentation, match_report


def make_project(prefix="origin"):
    org = Organization.objects.create(name="Acme Corp", slug=f"{prefix}-corp")
    owner = User.objects.create_user(
        username=f"{prefix}owner", email=f"{prefix}owner@example.com", password="pw123456789"
    )
    OrganizationMembership.objects.create(user=owner, organization=org, role=OrganizationMembership.Role.OWNER)
    project = Project.objects.create(organization=org, name="Warehouse", owner=owner)
    UserProjectRole.objects.create(user=owner, project=project, role=UserProjectRole.Role.OWNER)
    return org, owner, project


def make_datasource(project, owner, name="ds"):
    dbtype, _ = DBType.objects.get_or_create(
        code="postgresql", defaults={"name": "PostgreSQL", "driver": "psycopg", "default_port": 5432}
    )
    return DataSource.objects.create(
        project=project,
        db_type=dbtype,
        name=name,
        host="h",
        port=5432,
        database_name="db",
        username="u",
        password_encrypted="x",
        created_by=owner,
    )


def make_table(datasource, schema_name, table_name, columns=(), **kwargs):
    table = DsTable.objects.create(
        datasource=datasource, schema_name=schema_name, table_name=table_name, **kwargs
    )
    for position, column in enumerate(columns, start=1):
        DsColumn.objects.create(ds_table=table, name=column, data_type="varchar", ordinal_position=position)
    return table


class CaptureTests(TestCase):
    def setUp(self):
        self.org, self.owner, self.project = make_project("capture")
        self.datasource = make_datasource(self.project, self.owner)
        make_table(
            self.datasource,
            "dbo",
            "OINV",
            columns=["DocNum", "CardCode"],
            description="Sales invoice header",
            grain="one row per invoice",
            business_entity="Invoice",
            table_role="transaction",
        )

    def test_capture_copies_documentation_and_stamps_a_version(self):
        origin = OriginSystem.objects.create(name="SAP Business One", slug="sap-b1")
        origin.capture_from(self.datasource)

        self.assertEqual(origin.tables.count(), 1)
        table = origin.tables.first()
        self.assertEqual((table.schema_name, table.table_name), ("dbo", "OINV"))
        self.assertEqual(table.description, "Sales invoice header")
        self.assertEqual(table.grain, "one row per invoice")
        self.assertEqual(sorted(c.name for c in table.columns.all()), ["CardCode", "DocNum"])
        self.assertEqual(origin.version, 2)  # created at 1, bumped by the capture
        self.assertEqual(origin.source_datasource, self.datasource)
        self.assertIsNotNone(origin.captured_at)

    def test_recapture_replaces_rather_than_merges(self):
        origin = OriginSystem.objects.create(name="SAP Business One", slug="sap-b1")
        origin.capture_from(self.datasource)

        other = make_datasource(self.project, self.owner, name="ds2")
        make_table(other, "dbo", "ORDR", columns=["DocNum"])
        origin.capture_from(other)

        # A reference describes one coherent install; merging two would blend them.
        self.assertEqual([t.table_name for t in origin.tables.all()], ["ORDR"])
        self.assertEqual(origin.version, 3)

    def test_capture_never_carries_profiling_across_installs(self):
        table = self.datasource.tables.first()
        table.row_count = 12345
        table.profiling_data = {"rows": 12345}
        table.save()
        column = table.columns.first()
        column.profiling_stats = {"null_count": 7}
        column.save()

        origin = OriginSystem.objects.create(name="SAP B1", slug="sap")
        origin.capture_from(self.datasource)

        reference_table = origin.tables.first()
        # Those are facts about one client's data, not documentation.
        self.assertFalse(hasattr(reference_table, "row_count"))
        self.assertFalse(hasattr(reference_table.columns.first(), "profiling_stats"))


class MatchAndImportTests(TestCase):
    def setUp(self):
        self.org, self.owner, self.project = make_project("match")
        reference_source = make_datasource(self.project, self.owner, name="reference")
        make_table(
            reference_source,
            "dbo",
            "OINV",
            columns=["DocNum", "CardCode"],
            description="Sales invoice header",
            grain="one row per invoice",
            business_entity="Invoice",
            table_role="transaction",
        )
        make_table(reference_source, "dbo", "ORDR", columns=["DocNum"], description="Sales order header")
        self.origin = OriginSystem.objects.create(name="SAP Business One", slug="sap-b1")
        self.origin.capture_from(reference_source)

        self.target = make_datasource(self.project, self.owner, name="client")

    def test_exact_schema_table_column_match(self):
        make_table(self.target, "dbo", "OINV", columns=["DocNum", "CardCode", "CustomField"])
        report = match_report(self.target, self.origin)

        self.assertEqual(report.matched_tables, 1)
        self.assertEqual(report.matched_columns, 2)  # CustomField has no counterpart
        self.assertEqual(report.table_match_ratio, 1.0)
        self.assertFalse(report.is_low_match)

    def test_a_different_schema_is_diagnosed_not_just_scored_low(self):
        make_table(self.target, "SBODEMO", "OINV", columns=["DocNum"])
        make_table(self.target, "SBODEMO", "ORDR", columns=["DocNum"])
        report = match_report(self.target, self.origin)

        self.assertEqual(report.matched_tables, 0)
        self.assertTrue(report.is_low_match)
        self.assertEqual(len(report.schema_mismatches), 2)
        # The message must name the cause, not merely the percentage.
        self.assertIn("different schema", report.warning())
        self.assertIn("dbo", report.warning())

    def test_an_unrelated_datasource_is_reported_as_probably_wrong(self):
        make_table(self.target, "public", "customers", columns=["id"])
        make_table(self.target, "public", "orders", columns=["id"])
        report = match_report(self.target, self.origin)

        self.assertTrue(report.is_low_match)
        self.assertEqual(report.schema_mismatches, [])
        self.assertIn("Check that the right one was selected", report.warning())

    def test_import_writes_ai_description_and_never_touches_a_humans_words(self):
        table = make_table(
            self.target, "dbo", "OINV", columns=["DocNum"], description="Notre facture client"
        )
        column = table.columns.get(name="DocNum")
        column.description = "Numéro maison"
        column.save()

        import_documentation(self.target, self.origin)

        table.refresh_from_db()
        column.refresh_from_db()
        self.assertEqual(table.description, "Notre facture client")  # untouched
        self.assertEqual(table.ai_description, "Sales invoice header")  # the import
        self.assertEqual(column.description, "Numéro maison")
        self.assertEqual(column.ai_description, "")  # reference column had no text

    def test_import_fills_structured_fields_only_where_empty(self):
        table = make_table(
            self.target, "dbo", "OINV", columns=["DocNum"], grain="un enregistrement par ligne"
        )
        import_documentation(self.target, self.origin)

        table.refresh_from_db()
        # Grain was already answered for this client — left alone.
        self.assertEqual(table.grain, "un enregistrement par ligne")
        # These were not.
        self.assertEqual(table.business_entity, "Invoice")
        self.assertEqual(table.table_role, "transaction")

    def test_import_records_the_assignment_and_the_version_it_came_from(self):
        make_table(self.target, "dbo", "OINV", columns=["DocNum"])
        result = import_documentation(self.target, self.origin)

        self.target.refresh_from_db()
        self.assertEqual(self.target.origin_system, self.origin)
        self.assertEqual(self.target.origin_system_version, self.origin.version)
        self.assertEqual(result["tables_written"], 1)
        self.assertEqual(result["table_match_percent"], 100)

    def test_import_leaves_unmatched_tables_completely_alone(self):
        untouched = make_table(self.target, "public", "custom_thing", columns=["id"])
        make_table(self.target, "dbo", "OINV", columns=["DocNum"])

        import_documentation(self.target, self.origin)

        untouched.refresh_from_db()
        self.assertEqual(untouched.ai_description, "")
        self.assertEqual(untouched.business_entity, "")

    def test_low_match_threshold_is_the_documented_one(self):
        # Three tables, one matching -> 33%, just above the 30% threshold.
        make_table(self.target, "dbo", "OINV", columns=["DocNum"])
        make_table(self.target, "public", "a", columns=["id"])
        make_table(self.target, "public", "b", columns=["id"])
        report = match_report(self.target, self.origin)

        self.assertGreater(report.table_match_ratio, LOW_MATCH_THRESHOLD)
        self.assertFalse(report.is_low_match)
        self.assertEqual(report.warning(), "")


class OriginSystemApiTests(APITestCase):
    def setUp(self):
        self.org, self.owner, self.project = make_project("api")
        self.datasource = make_datasource(self.project, self.owner)
        make_table(self.datasource, "dbo", "OINV", columns=["DocNum"], description="Sales invoice header")

        self.superuser = User.objects.create_superuser(
            username="root", email="root@example.com", password="pw123456789"
        )
        OrganizationMembership.objects.create(
            user=self.superuser, organization=self.org, role=OrganizationMembership.Role.OWNER
        )
        UserProjectRole.objects.create(user=self.superuser, project=self.project, role=UserProjectRole.Role.OWNER)

    def auth_as(self, user):
        login = self.client.post(
            "/api/v1/auth/login/", {"username": user.username, "password": "pw123456789"}
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")

    def test_a_normal_user_cannot_create_an_origin_system(self):
        self.auth_as(self.owner)
        response = self.client.post("/api/v1/origin-systems/", {"name": "SAP B1"})
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_a_super_user_can_create_one_and_the_slug_is_derived(self):
        self.auth_as(self.superuser)
        response = self.client.post("/api/v1/origin-systems/", {"name": "SAP Business One"})

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(response.data["slug"], "sap-business-one")
        self.assertEqual(response.data["table_count"], 0)

    def test_a_normal_user_can_list_active_origin_systems(self):
        OriginSystem.objects.create(name="SAP B1", slug="sap-b1")
        OriginSystem.objects.create(name="Retired", slug="retired", is_active=False)

        self.auth_as(self.owner)
        response = self.client.get("/api/v1/origin-systems/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        # A retired reference is hidden from the assignment picker…
        self.assertEqual([row["name"] for row in response.data], ["SAP B1"])

        # …but a super user still sees it, to reactivate or inspect it.
        self.auth_as(self.superuser)
        response = self.client.get("/api/v1/origin-systems/")
        self.assertEqual(sorted(row["name"] for row in response.data), ["Retired", "SAP B1"])

    def test_capture_is_super_user_only(self):
        origin = OriginSystem.objects.create(name="SAP B1", slug="sap-b1")

        self.auth_as(self.owner)
        forbidden = self.client.post(
            f"/api/v1/origin-systems/{origin.id}/capture/", {"datasource": self.datasource.id}
        )
        self.assertEqual(forbidden.status_code, status.HTTP_403_FORBIDDEN)

        self.auth_as(self.superuser)
        response = self.client.post(
            f"/api/v1/origin-systems/{origin.id}/capture/", {"datasource": self.datasource.id}
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data["table_count"], 1)

    def test_a_normal_user_can_preview_the_match_then_assign(self):
        origin = OriginSystem.objects.create(name="SAP B1", slug="sap-b1")
        origin.capture_from(self.datasource)
        target = make_datasource(self.project, self.owner, name="client")
        make_table(target, "dbo", "OINV", columns=["DocNum"])

        self.auth_as(self.owner)
        preview = self.client.get(
            f"/api/v1/datasources/{target.id}/origin-system-match/?origin_system={origin.id}"
        )
        self.assertEqual(preview.status_code, status.HTTP_200_OK, preview.data)
        self.assertEqual(preview.data["table_match_percent"], 100)
        # A dry run writes nothing.
        target.refresh_from_db()
        self.assertIsNone(target.origin_system)

        assign = self.client.post(
            f"/api/v1/datasources/{target.id}/origin-system/", {"origin_system": origin.id}
        )
        self.assertEqual(assign.status_code, status.HTTP_200_OK, assign.data)
        target.refresh_from_db()
        self.assertEqual(target.origin_system, origin)
        self.assertEqual(target.tables.first().ai_description, "Sales invoice header")

    def test_assignment_is_refused_on_a_project_the_user_has_no_rights_on(self):
        origin = OriginSystem.objects.create(name="SAP B1", slug="sap-b1")
        origin.capture_from(self.datasource)
        _, other_owner, other_project = make_project("foreign")
        foreign = make_datasource(other_project, other_owner, name="foreign-ds")

        self.auth_as(self.owner)
        response = self.client.post(
            f"/api/v1/datasources/{foreign.id}/origin-system/", {"origin_system": origin.id}
        )
        self.assertIn(response.status_code, (status.HTTP_403_FORBIDDEN, status.HTTP_404_NOT_FOUND))

    def test_unassigning_keeps_the_documentation_already_imported(self):
        origin = OriginSystem.objects.create(name="SAP B1", slug="sap-b1")
        origin.capture_from(self.datasource)
        target = make_datasource(self.project, self.owner, name="client")
        table = make_table(target, "dbo", "OINV", columns=["DocNum"])
        import_documentation(target, origin)

        self.auth_as(self.owner)
        response = self.client.delete(f"/api/v1/datasources/{target.id}/origin-system/")

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        target.refresh_from_db()
        table.refresh_from_db()
        self.assertIsNone(target.origin_system)
        # The text is this catalogue's own now; wiping it would be worse.
        self.assertEqual(table.ai_description, "Sales invoice header")

    def test_the_datasource_payload_exposes_the_assignment_and_both_versions(self):
        origin = OriginSystem.objects.create(name="SAP B1", slug="sap-b1")
        origin.capture_from(self.datasource)
        target = make_datasource(self.project, self.owner, name="client")
        make_table(target, "dbo", "OINV", columns=["DocNum"])
        import_documentation(target, origin)
        origin.capture_from(self.datasource)  # the reference moves on

        self.auth_as(self.owner)
        response = self.client.get(f"/api/v1/datasources/{target.id}/")

        self.assertEqual(response.data["origin_system_name"], "SAP B1")
        self.assertLess(
            response.data["origin_system_version"], response.data["origin_system_current_version"]
        )


class CaptureSourcePickerTests(APITestCase):
    """The picker offers only datasources with documentation to capture, so
    the useful ones aren't buried among empty or undocumented ones."""

    def setUp(self):
        self.org, self.owner, self.project = make_project("picker")
        self.superuser = User.objects.create_superuser(
            username="pickerroot", email="pickerroot@example.com", password="pw123456789"
        )
        self.documented = make_datasource(self.project, self.owner, name="SAP B1 Demo")
        make_table(self.documented, "dbo", "OINV", columns=["DocNum"], description="Sales invoice header")
        make_table(self.documented, "dbo", "ORDR", columns=["DocNum"])
        # Connected but never introspected — capturing from it yields nothing.
        self.empty = make_datasource(self.project, self.owner, name="Never introspected")
        # Introspected but undocumented: a real catalogue, no text to carry.
        self.undocumented = make_datasource(self.project, self.owner, name="Introspected only")
        make_table(self.undocumented, "public", "orders", columns=["id"])

    def auth(self):
        login = self.client.post(
            "/api/v1/auth/login/", {"username": self.superuser.username, "password": "pw123456789"}
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")

    def test_only_datasources_with_documentation_to_capture_are_offered(self):
        self.auth()
        response = self.client.get("/api/v1/origin-systems/capture-sources/")

        names = [row["name"] for row in response.data]
        self.assertEqual(names, ["SAP B1 Demo"])
        # Neither an empty catalogue nor an undocumented one is worth capturing.
        self.assertNotIn("Never introspected", names)
        self.assertNotIn("Introspected only", names)

    def test_an_install_documented_only_by_the_ai_is_still_offered(self):
        """Capture copies ai_description too, falling back to it when no human
        has written a description — so AI-only documentation is capturable."""
        ai_only = make_datasource(self.project, self.owner, name="AI drafted")
        make_table(ai_only, "dbo", "OCRD", columns=["CardCode"], ai_description="Business partner master")

        self.auth()
        response = self.client.get("/api/v1/origin-systems/capture-sources/")

        row = next(r for r in response.data if r["name"] == "AI drafted")
        self.assertEqual(row["documented_table_count"], 1)

    def test_most_documented_first_with_a_count_that_means_the_same_as_the_filter(self):
        bigger = make_datasource(self.project, self.owner, name="Bigger")
        for index in range(5):
            make_table(bigger, "dbo", f"T{index}", columns=["id"], description="doc")

        self.auth()
        response = self.client.get("/api/v1/origin-systems/capture-sources/")

        self.assertEqual([row["name"] for row in response.data], ["Bigger", "SAP B1 Demo"])
        sap = next(row for row in response.data if row["name"] == "SAP B1 Demo")
        self.assertEqual((sap["table_count"], sap["documented_table_count"]), (2, 1))

    def test_still_super_user_only(self):
        login = self.client.post(
            "/api/v1/auth/login/", {"username": self.owner.username, "password": "pw123456789"}
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")
        response = self.client.get("/api/v1/origin-systems/capture-sources/")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)


class LogoTests(APITestCase):
    """Regression guard: a DRF-built logo URL would come from the request,
    which arrives from the Next BFF, so it would point at http://backend:8000 —
    a host no browser can resolve. The bytes are served here instead and
    proxied by the BFF."""

    def setUp(self):
        self.org, self.owner, self.project = make_project("logo")
        self.superuser = User.objects.create_superuser(
            username="logoroot", email="logoroot@example.com", password="pw123456789"
        )
        self.origin = OriginSystem.objects.create(name="SAP B1", slug="sap-b1-logo")

    def auth_as(self, user):
        login = self.client.post(
            "/api/v1/auth/login/", {"username": user.username, "password": "pw123456789"}
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")

    @staticmethod
    def png_bytes():
        # Smallest valid PNG, so the test exercises a real ImageField upload.
        import base64

        return base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
        )

    def test_the_payload_advertises_a_flag_not_an_unreachable_url(self):
        self.auth_as(self.owner)
        response = self.client.get("/api/v1/origin-systems/")
        row = next(r for r in response.data if r["id"] == self.origin.id)

        self.assertIn("has_logo", row)
        self.assertFalse(row["has_logo"])

    def test_uploading_a_logo_then_serving_its_bytes(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        self.auth_as(self.superuser)
        upload = SimpleUploadedFile("logo.png", self.png_bytes(), content_type="image/png")
        patched = self.client.patch(
            f"/api/v1/origin-systems/{self.origin.id}/", {"logo": upload}, format="multipart"
        )
        self.assertEqual(patched.status_code, status.HTTP_200_OK, patched.data)
        self.assertTrue(patched.data["has_logo"])

        served = self.client.get(f"/api/v1/origin-systems/{self.origin.id}/logo/")
        self.assertEqual(served.status_code, status.HTTP_200_OK)
        self.assertEqual(b"".join(served.streaming_content), self.png_bytes())

    def test_a_system_without_a_logo_is_a_clean_404(self):
        self.auth_as(self.superuser)
        response = self.client.get(f"/api/v1/origin-systems/{self.origin.id}/logo/")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_any_authenticated_user_may_read_a_logo(self):
        """Logos appear in the assignment picker, which is not super-user
        territory."""
        from django.core.files.uploadedfile import SimpleUploadedFile

        self.origin.logo.save("logo.png", SimpleUploadedFile("logo.png", self.png_bytes()), save=True)

        self.auth_as(self.owner)
        response = self.client.get(f"/api/v1/origin-systems/{self.origin.id}/logo/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_the_datasource_payload_also_carries_the_flag(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        self.origin.logo.save("logo.png", SimpleUploadedFile("logo.png", self.png_bytes()), save=True)
        target = make_datasource(self.project, self.owner, name="client")
        target.origin_system = self.origin
        target.save(update_fields=["origin_system"])

        self.auth_as(self.owner)
        response = self.client.get(f"/api/v1/datasources/{target.id}/")

        self.assertTrue(response.data["origin_system_has_logo"])
        self.assertNotIn("origin_system_logo", response.data)
