from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APITestCase

from apps.catalog.models import DsColumn, DsTable
from apps.datasources.models import DataSource, DBType
from apps.llm.client import LLMError
from apps.organizations.models import Organization, OrganizationMembership
from apps.projects.models import Project, UserProjectRole

from .agent import chat_turn, suggest_relevant_tables
from .models import QueryExec, QueryExecMessage
from .preview import run_preview


def make_project(prefix="acme"):
    org = Organization.objects.create(name="Acme Corp", slug=f"{prefix}-corp")
    owner = User.objects.create_user(
        username=f"{prefix}owner", email=f"{prefix}owner@example.com", password="pw123456789"
    )
    OrganizationMembership.objects.create(user=owner, organization=org, role=OrganizationMembership.Role.OWNER)
    project = Project.objects.create(organization=org, name="Warehouse", owner=owner)
    UserProjectRole.objects.create(user=owner, project=project, role=UserProjectRole.Role.OWNER)
    return org, owner, project


def make_datasource(project, owner, suffix=""):
    pg_type = DBType.objects.get(code="postgresql")
    return DataSource.objects.create(
        project=project,
        db_type=pg_type,
        name=f"ds{suffix}",
        host="x",
        port=5432,
        database_name="x",
        username="x",
        password_encrypted="x",
        created_by=owner,
    )


def make_table(datasource, table_name, schema_name="public"):
    table = DsTable.objects.create(datasource=datasource, schema_name=schema_name, table_name=table_name)
    DsColumn.objects.create(ds_table=table, name="id", is_primary_key=True, data_type="int")
    return table


class QueryExecModelTests(TestCase):
    def setUp(self):
        self.org, self.owner, self.project = make_project("model")
        self.datasource = make_datasource(self.project, self.owner)

    def test_editing_source_sql_after_final_reverts_to_generated(self):
        qe = QueryExec.objects.create(
            project=self.project, datasource=self.datasource, source_sql="SELECT 1", status=QueryExec.Status.FINAL
        )
        qe.source_sql = "SELECT 2"
        qe.save()
        self.assertEqual(qe.status, QueryExec.Status.GENERATED)

    def test_saving_without_sql_change_keeps_final_status(self):
        qe = QueryExec.objects.create(
            project=self.project, datasource=self.datasource, source_sql="SELECT 1", status=QueryExec.Status.FINAL
        )
        qe.execution_log = ""  # unrelated field edit
        qe.save()
        self.assertEqual(qe.status, QueryExec.Status.FINAL)


class QueryExecTableSeqTests(TestCase):
    """"Query n" naming — SQL_DEV.md §17: one sequence per datasource."""

    def setUp(self):
        self.org, self.owner, self.project = make_project("seq")
        self.datasource = make_datasource(self.project, self.owner)

    def make_query(self, datasource=None):
        return QueryExec.objects.create(project=self.project, datasource=datasource or self.datasource)

    def test_numbers_run_per_datasource(self):
        self.assertEqual(self.make_query().table_seq, 1)
        self.assertEqual(self.make_query().table_seq, 2)
        # Another datasource starts its own sequence over at 1.
        other_datasource = make_datasource(self.project, self.owner, suffix="2")
        self.assertEqual(self.make_query(other_datasource).table_seq, 1)

    def test_moving_to_another_datasource_renumbers_into_its_sequence(self):
        other_datasource = make_datasource(self.project, self.owner, suffix="2")
        QueryExec.objects.create(project=self.project, datasource=other_datasource)  # other has Query 1
        query = self.make_query()
        self.assertEqual(query.table_seq, 1)

        query.datasource = other_datasource
        query.save()

        query.refresh_from_db()
        self.assertEqual(query.table_seq, 2)

    def test_number_survives_edits_to_the_worksheet(self):
        query = self.make_query()
        self.make_query()
        query.source_sql = "SELECT 1"
        query.save()
        query.refresh_from_db()
        self.assertEqual(query.table_seq, 1)

    def test_archiving_leaves_a_hole_rather_than_renumbering(self):
        first, second, third = (self.make_query() for _ in range(3))
        second.is_archived = True
        second.save(update_fields=["is_archived"])

        first.refresh_from_db()
        third.refresh_from_db()
        self.assertEqual([first.table_seq, third.table_seq], [1, 3])

    def test_a_new_worksheet_never_reuses_an_archived_number(self):
        self.make_query()
        archived = self.make_query()
        archived.is_archived = True
        archived.save(update_fields=["is_archived"])

        self.assertEqual(self.make_query().table_seq, 3)


class ChatTurnTests(TestCase):
    def setUp(self):
        self.org, self.owner, self.project = make_project("chat")
        self.datasource = make_datasource(self.project, self.owner)
        self.table = make_table(self.datasource, "orders")

    @patch("apps.sqldev.agent.generate_structured")
    def test_first_turn_uses_prompt_and_creates_messages(self, mock_generate):
        mock_generate.return_value = {"sql": "SELECT * FROM orders", "message": "Here you go.", "warnings": []}
        qe = QueryExec.objects.create(project=self.project, datasource=self.datasource, prompt="all orders")

        qe, user_msg, assistant_msg = chat_turn(qe)

        self.assertEqual(qe.source_sql, "SELECT * FROM orders")
        self.assertEqual(qe.status, QueryExec.Status.GENERATED)
        self.assertEqual(user_msg.role, QueryExecMessage.Role.USER)
        self.assertEqual(user_msg.content, "all orders")
        self.assertEqual(assistant_msg.role, QueryExecMessage.Role.ASSISTANT)
        self.assertEqual(qe.messages.count(), 2)

    @patch("apps.sqldev.agent.generate_structured")
    def test_subsequent_turn_uses_explicit_message_not_prompt(self, mock_generate):
        mock_generate.return_value = {"sql": "SELECT * FROM orders LIMIT 10", "message": "Added a limit.", "warnings": []}
        qe = QueryExec.objects.create(
            project=self.project, datasource=self.datasource, prompt="all orders", source_sql="SELECT * FROM orders"
        )
        QueryExecMessage.objects.create(query_exec=qe, role=QueryExecMessage.Role.USER, content="all orders")
        QueryExecMessage.objects.create(query_exec=qe, role=QueryExecMessage.Role.ASSISTANT, content="Here you go.")

        qe, user_msg, _ = chat_turn(qe, message="only the first 10")

        self.assertEqual(user_msg.content, "only the first 10")
        self.assertEqual(qe.source_sql, "SELECT * FROM orders LIMIT 10")

    @patch("apps.sqldev.agent.generate_structured")
    def test_unknown_table_reference_is_appended_as_warning(self, mock_generate):
        mock_generate.return_value = {"sql": "SELECT * FROM ordrs", "message": "Here you go.", "warnings": []}
        qe = QueryExec.objects.create(project=self.project, datasource=self.datasource, prompt="typo table")

        _, _, assistant_msg = chat_turn(qe)

        self.assertIn("ordrs", assistant_msg.content)
        self.assertIn("Warnings", assistant_msg.content)

    @patch("apps.sqldev.agent.generate_structured")
    def test_no_warning_for_known_table(self, mock_generate):
        mock_generate.return_value = {"sql": "SELECT * FROM orders", "message": "Here you go.", "warnings": []}
        qe = QueryExec.objects.create(project=self.project, datasource=self.datasource, prompt="all orders")

        _, _, assistant_msg = chat_turn(qe)

        self.assertNotIn("Warnings", assistant_msg.content)

    def test_raises_without_message_or_prompt(self):
        qe = QueryExec.objects.create(project=self.project, datasource=self.datasource)
        with self.assertRaises(ValueError):
            chat_turn(qe)


class RelevantTablesTests(TestCase):
    """SQL_DEV.md §3.1 — the table-relevance filter pass that keeps the chat
    prompt's catalog summary from scaling with every table in the datasource,
    the same two-pass shape as kpis.lineage_mapper's TABLE_TOP_N cap."""

    def setUp(self):
        self.org, self.owner, self.project = make_project("reltables")
        self.datasource = make_datasource(self.project, self.owner)
        self.orders = make_table(self.datasource, "orders")
        self.customers = make_table(self.datasource, "customers")

    @patch("apps.sqldev.agent.generate_structured")
    def test_filters_by_threshold_and_sets_relevant_tables(self, mock_generate):
        mock_generate.return_value = {
            "tables": [
                {"table_id": self.orders.id, "likelihood": 80},
                {"table_id": self.customers.id, "likelihood": 3},
            ]
        }
        qe = QueryExec.objects.create(project=self.project, datasource=self.datasource, prompt="orders by customer")

        relevant = suggest_relevant_tables(qe)

        self.assertEqual([t.id for t in relevant], [self.orders.id])
        self.assertEqual(list(qe.relevant_tables.values_list("id", flat=True)), [self.orders.id])

    @patch("apps.sqldev.agent.TABLE_TOP_N", 1)
    @patch("apps.sqldev.agent.generate_structured")
    def test_relevant_tables_capped_to_top_n_even_when_more_clear_the_floor(self, mock_generate):
        mock_generate.return_value = {
            "tables": [
                {"table_id": self.orders.id, "likelihood": 50},
                {"table_id": self.customers.id, "likelihood": 90},
            ]
        }
        qe = QueryExec.objects.create(project=self.project, datasource=self.datasource, prompt="x")

        relevant = suggest_relevant_tables(qe)

        self.assertEqual([t.id for t in relevant], [self.customers.id])

    @patch("apps.sqldev.agent.generate_structured")
    def test_suggest_relevant_tables_overwrites_previous_selection(self, mock_generate):
        qe = QueryExec.objects.create(project=self.project, datasource=self.datasource, prompt="x")
        qe.relevant_tables.set([self.customers])

        mock_generate.return_value = {"tables": [{"table_id": self.orders.id, "likelihood": 80}]}
        suggest_relevant_tables(qe)

        self.assertEqual(list(qe.relevant_tables.values_list("id", flat=True)), [self.orders.id])

    @patch("apps.sqldev.agent.generate_structured")
    def test_chat_turn_seeds_relevant_tables_on_first_turn(self, mock_generate):
        mock_generate.side_effect = [
            {"tables": [{"table_id": self.orders.id, "likelihood": 80}]},
            {"sql": "SELECT * FROM orders", "message": "ok", "warnings": []},
        ]
        qe = QueryExec.objects.create(project=self.project, datasource=self.datasource, prompt="all orders")

        chat_turn(qe)

        self.assertEqual(list(qe.relevant_tables.values_list("id", flat=True)), [self.orders.id])
        second_call_prompt = mock_generate.call_args_list[1].kwargs["prompt"]
        self.assertIn("orders", second_call_prompt)
        self.assertNotIn("customers", second_call_prompt)

    @patch("apps.sqldev.agent.generate_structured")
    def test_chat_turn_does_not_reseed_after_human_curates(self, mock_generate):
        qe = QueryExec.objects.create(project=self.project, datasource=self.datasource, prompt="all orders")
        qe.relevant_tables.set([self.customers])  # human already curated a set that excludes 'orders'

        mock_generate.return_value = {"sql": "SELECT * FROM customers", "message": "ok", "warnings": []}
        chat_turn(qe)

        mock_generate.assert_called_once()  # no table-suggestion call — relevant_tables wasn't empty
        self.assertEqual(list(qe.relevant_tables.values_list("id", flat=True)), [self.customers.id])


class RunPreviewTests(TestCase):
    def setUp(self):
        self.org, self.owner, self.project = make_project("prev")
        self.datasource = make_datasource(self.project, self.owner)

    def test_raises_if_no_sql(self):
        qe = QueryExec.objects.create(project=self.project, datasource=self.datasource)
        with self.assertRaises(ValueError):
            run_preview(qe)

    @patch("apps.sqldev.preview.run_read_only_query")
    def test_success_updates_sample_and_status(self, mock_run):
        mock_run.return_value = {"columns": ["id"], "rows": [[1], [2]], "row_count": 2, "truncated": False}
        qe = QueryExec.objects.create(
            project=self.project, datasource=self.datasource, source_sql="SELECT id FROM orders", status=QueryExec.Status.DRAFT
        )

        qe = run_preview(qe)

        self.assertEqual(qe.status, QueryExec.Status.GENERATED)
        self.assertEqual(qe.preview_sample["row_count"], 2)
        self.assertEqual(qe.last_previewed_sql, "SELECT id FROM orders")
        self.assertEqual(qe.execution_log, "")

    @patch("apps.sqldev.preview.run_read_only_query")
    def test_failure_sets_failed_status_without_touching_stale_sample(self, mock_run):
        qe = QueryExec.objects.create(
            project=self.project,
            datasource=self.datasource,
            source_sql="SELECT id FROM orders",
            status=QueryExec.Status.GENERATED,
            preview_sample={"columns": ["id"], "rows": [[1]], "row_count": 1, "truncated": False},
        )
        mock_run.side_effect = RuntimeError("connection refused")

        qe = run_preview(qe)

        self.assertEqual(qe.status, QueryExec.Status.FAILED)
        self.assertIn("connection refused", qe.execution_log)
        self.assertEqual(qe.preview_sample["row_count"], 1)  # stale-but-valid prior preview untouched

    def test_unsafe_sql_is_rejected_without_touching_the_database(self):
        # No mocking of run_read_only_query here: validate_read_only_select
        # rejects this before any connection is attempted, so this exercises
        # the real guardrail with no network/DB dependency.
        qe = QueryExec.objects.create(
            project=self.project, datasource=self.datasource, source_sql="DELETE FROM orders", status=QueryExec.Status.GENERATED
        )

        qe = run_preview(qe)

        self.assertEqual(qe.status, QueryExec.Status.FAILED)
        self.assertIn("SELECT", qe.execution_log)


class QueryExecApiTests(APITestCase):
    def setUp(self):
        self.org, self.owner, self.project = make_project("api")
        self.datasource = make_datasource(self.project, self.owner)

        self.viewer = User.objects.create_user(username="viewer", email="viewer@example.com", password="pw123456789")
        OrganizationMembership.objects.create(user=self.viewer, organization=self.org, role=OrganizationMembership.Role.MEMBER)
        UserProjectRole.objects.create(user=self.viewer, project=self.project, role=UserProjectRole.Role.VIEWER)

        self.sql_dev = User.objects.create_user(username="sqldev", email="sqldev@example.com", password="pw123456789")
        OrganizationMembership.objects.create(user=self.sql_dev, organization=self.org, role=OrganizationMembership.Role.MEMBER)
        UserProjectRole.objects.create(user=self.sql_dev, project=self.project, role=UserProjectRole.Role.SQL_DEV)

    def auth_as(self, user):
        login = self.client.post("/api/v1/auth/login/", {"username": user.username, "password": "pw123456789"})
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")

    def test_viewer_can_list_but_not_create(self):
        self.auth_as(self.viewer)
        response = self.client.get(f"/api/v1/projects/{self.project.id}/query-execs/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        response = self.client.post(
            f"/api/v1/projects/{self.project.id}/query-execs/",
            {"datasource": self.datasource.id, "prompt": "x"},
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_sql_dev_role_can_create(self):
        self.auth_as(self.sql_dev)
        response = self.client.post(
            f"/api/v1/projects/{self.project.id}/query-execs/",
            {"datasource": self.datasource.id, "prompt": "x"},
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["status"], "draft")

    def test_table_seq_is_served_and_cannot_be_set_by_the_client(self):
        self.auth_as(self.sql_dev)
        created = self.client.post(
            f"/api/v1/projects/{self.project.id}/query-execs/",
            {"datasource": self.datasource.id, "prompt": "x", "table_seq": 99},
        )
        self.assertEqual(created.data["table_seq"], 1)

        listed = self.client.get(f"/api/v1/projects/{self.project.id}/query-execs/")
        self.assertEqual(listed.data["results"][0]["table_seq"], 1)

    def test_create_rejects_datasource_from_another_project(self):
        _, other_owner, other_project = make_project("other")
        other_datasource = make_datasource(other_project, other_owner)
        self.auth_as(self.sql_dev)
        response = self.client.post(
            f"/api/v1/projects/{self.project.id}/query-execs/",
            {"datasource": other_datasource.id, "prompt": "x"},
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    @patch("apps.sqldev.views.chat_turn")
    def test_chat_endpoint_calls_agent(self, mock_chat_turn):
        qe = QueryExec.objects.create(project=self.project, datasource=self.datasource, prompt="x")

        def fake_chat_turn(query_exec, message=None, provider=None, triggered_by=None):
            query_exec.source_sql = "SELECT 1"
            query_exec.status = QueryExec.Status.GENERATED
            query_exec.save()
            return query_exec, None, None

        mock_chat_turn.side_effect = fake_chat_turn
        self.auth_as(self.sql_dev)
        response = self.client.post(f"/api/v1/query-execs/{qe.id}/chat/", {"message": "hello"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["source_sql"], "SELECT 1")
        mock_chat_turn.assert_called_once()

    @patch("apps.sqldev.views.chat_turn")
    def test_chat_endpoint_surfaces_llm_error(self, mock_chat_turn):
        mock_chat_turn.side_effect = LLMError("provider exploded")
        qe = QueryExec.objects.create(project=self.project, datasource=self.datasource, prompt="x")
        self.auth_as(self.sql_dev)
        response = self.client.post(f"/api/v1/query-execs/{qe.id}/chat/", {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_502_BAD_GATEWAY)

    @patch("apps.sqldev.views.suggest_relevant_tables")
    def test_suggest_tables_endpoint_calls_agent(self, mock_suggest):
        qe = QueryExec.objects.create(project=self.project, datasource=self.datasource, prompt="x")
        table = make_table(self.datasource, "orders")

        def fake_suggest(query_exec, provider=None, triggered_by=None):
            query_exec.relevant_tables.set([table])
            return [table]

        mock_suggest.side_effect = fake_suggest
        self.auth_as(self.sql_dev)
        response = self.client.post(f"/api/v1/query-execs/{qe.id}/suggest-tables/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["relevant_tables"], [table.id])
        mock_suggest.assert_called_once()

    @patch("apps.sqldev.views.suggest_relevant_tables")
    def test_suggest_tables_endpoint_surfaces_llm_error(self, mock_suggest):
        mock_suggest.side_effect = LLMError("provider exploded")
        qe = QueryExec.objects.create(project=self.project, datasource=self.datasource, prompt="x")
        self.auth_as(self.sql_dev)
        response = self.client.post(f"/api/v1/query-execs/{qe.id}/suggest-tables/")
        self.assertEqual(response.status_code, status.HTTP_502_BAD_GATEWAY)

    def test_related_knowledge_lists_the_insights_the_prompt_will_carry(self):
        """The right rail shows these next to the relevant tables, so the
        endpoint must return exactly what `documented_rules` injects — not a
        second selection with its own rules."""
        from apps.knowledge.models import DocInsight, DsDocument, UsageTag

        qe = QueryExec.objects.create(project=self.project, datasource=self.datasource, prompt="x")
        table = make_table(self.datasource, "orders")
        qe.relevant_tables.set([table])

        document = DsDocument.objects.create(datasource=self.datasource, title="Sales handbook")
        DocInsight.objects.create(
            document=document,
            kind=DocInsight.Kind.BUSINESS_RULE,
            statement="Cancelled orders are excluded from revenue.",
            usage_tags=[UsageTag.SQL_DEV],
            ds_table=table,
            status=DocInsight.Status.ACCEPTED,
        )
        # Tagged for another consumer, so it must not show up here.
        DocInsight.objects.create(
            document=document,
            kind=DocInsight.Kind.GRAIN,
            statement="One row per shipment.",
            usage_tags=[UsageTag.KPI],
            ds_table=table,
            status=DocInsight.Status.ACCEPTED,
        )

        self.auth_as(self.sql_dev)
        response = self.client.get(f"/api/v1/query-execs/{qe.id}/related-knowledge/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual([i["statement"] for i in response.data], ["Cancelled orders are excluded from revenue."])
        self.assertEqual(response.data[0]["document_title"], "Sales handbook")

    def test_related_knowledge_follows_the_relevant_tables_selection(self):
        """Dropping a table from the context drops the rules that came with
        it — the rail would otherwise claim rules are applied that aren't."""
        from apps.knowledge.models import DocInsight, DsDocument, UsageTag

        qe = QueryExec.objects.create(project=self.project, datasource=self.datasource, prompt="x")
        orders = make_table(self.datasource, "orders")
        invoices = make_table(self.datasource, "invoices")
        document = DsDocument.objects.create(datasource=self.datasource, title="Handbook")
        DocInsight.objects.create(
            document=document,
            kind=DocInsight.Kind.BUSINESS_RULE,
            statement="Invoices are net of tax.",
            usage_tags=[UsageTag.SQL_DEV],
            ds_table=invoices,
            status=DocInsight.Status.ACCEPTED,
        )

        self.auth_as(self.sql_dev)
        qe.relevant_tables.set([invoices])
        self.assertEqual(len(self.client.get(f"/api/v1/query-execs/{qe.id}/related-knowledge/").data), 1)

        qe.relevant_tables.set([orders])
        self.assertEqual(self.client.get(f"/api/v1/query-execs/{qe.id}/related-knowledge/").data, [])

    def test_related_knowledge_is_readable_by_a_viewer(self):
        """It reads documentation and calls no provider, so it's VIEW, not RUN."""
        qe = QueryExec.objects.create(project=self.project, datasource=self.datasource, prompt="x")
        self.auth_as(self.viewer)
        response = self.client.get(f"/api/v1/query-execs/{qe.id}/related-knowledge/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_relevant_tables_can_be_edited_manually(self):
        qe = QueryExec.objects.create(project=self.project, datasource=self.datasource, prompt="x")
        table = make_table(self.datasource, "orders")
        self.auth_as(self.sql_dev)
        response = self.client.patch(f"/api/v1/query-execs/{qe.id}/", {"relevant_tables": [table.id]}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["relevant_tables"], [table.id])
        self.assertEqual(response.data["relevant_tables_detail"][0]["table_name"], "orders")

        response = self.client.patch(f"/api/v1/query-execs/{qe.id}/", {"relevant_tables": []}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["relevant_tables"], [])

    def test_relevant_tables_rejects_table_from_another_datasource(self):
        qe = QueryExec.objects.create(project=self.project, datasource=self.datasource, prompt="x")
        other_datasource = make_datasource(self.project, self.owner, suffix="2")
        other_table = make_table(other_datasource, "other")
        self.auth_as(self.sql_dev)
        response = self.client.patch(
            f"/api/v1/query-execs/{qe.id}/", {"relevant_tables": [other_table.id]}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    @patch("apps.sqldev.views.run_preview")
    def test_preview_endpoint(self, mock_run_preview):
        qe = QueryExec.objects.create(
            project=self.project, datasource=self.datasource, source_sql="SELECT 1", status=QueryExec.Status.GENERATED
        )

        def fake_run_preview(query_exec):
            query_exec.preview_sample = {"columns": ["x"], "rows": [[1]], "row_count": 1, "truncated": False}
            query_exec.last_previewed_sql = query_exec.source_sql
            query_exec.save()
            return query_exec

        mock_run_preview.side_effect = fake_run_preview
        self.auth_as(self.sql_dev)
        response = self.client.post(f"/api/v1/query-execs/{qe.id}/preview/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["preview_sample"]["row_count"], 1)

    def test_finalize_rejected_without_a_clean_preview(self):
        qe = QueryExec.objects.create(
            project=self.project, datasource=self.datasource, source_sql="SELECT 1", status=QueryExec.Status.GENERATED
        )
        self.auth_as(self.sql_dev)
        response = self.client.post(f"/api/v1/query-execs/{qe.id}/finalize/")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["code"], "not_previewed")

    def test_finalize_rejected_if_sql_edited_since_last_preview(self):
        qe = QueryExec.objects.create(
            project=self.project,
            datasource=self.datasource,
            source_sql="SELECT 1, 2",
            last_previewed_sql="SELECT 1",
            status=QueryExec.Status.GENERATED,
        )
        self.auth_as(self.sql_dev)
        response = self.client.post(f"/api/v1/query-execs/{qe.id}/finalize/")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_finalize_succeeds_after_clean_preview(self):
        qe = QueryExec.objects.create(
            project=self.project,
            datasource=self.datasource,
            source_sql="SELECT 1",
            last_previewed_sql="SELECT 1",
            status=QueryExec.Status.GENERATED,
        )
        self.auth_as(self.sql_dev)
        response = self.client.post(f"/api/v1/query-execs/{qe.id}/finalize/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["status"], "final")

    def test_lineage_endpoint_lists_the_source_tables_the_sql_reads(self):
        orders = make_table(self.datasource, "orders")
        qe = QueryExec.objects.create(
            project=self.project,
            datasource=self.datasource,
            source_sql="WITH recent AS (SELECT * FROM orders) SELECT * FROM recent JOIN missing_table m ON 1=1",
        )
        self.auth_as(self.viewer)
        response = self.client.get(f"/api/v1/query-execs/{qe.id}/lineage/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            response.data["tables"],
            [{"id": orders.id, "schema_name": "public", "table_name": "orders", "reference": "orders"}],
        )
        self.assertEqual(response.data["unresolved"], ["missing_table"])
        self.assertEqual(response.data["ambiguous"], [])

    def test_convert_endpoint_no_longer_exists(self):
        qe = QueryExec.objects.create(
            project=self.project, datasource=self.datasource, source_sql="SELECT 1", status=QueryExec.Status.FINAL
        )
        self.auth_as(self.sql_dev)
        response = self.client.post(f"/api/v1/query-execs/{qe.id}/convert/")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_manual_sql_edit_allowed_and_reverts_status(self):
        qe = QueryExec.objects.create(
            project=self.project,
            datasource=self.datasource,
            source_sql="SELECT 1",
            status=QueryExec.Status.FINAL,
        )
        self.auth_as(self.sql_dev)
        response = self.client.patch(f"/api/v1/query-execs/{qe.id}/", {"source_sql": "SELECT 2"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["status"], "generated")


class QueryExecArchiveApiTests(APITestCase):
    """SQL_DEV.md §14 — archiving hides a worksheet from normal use without
    deleting it."""

    def setUp(self):
        self.org, self.owner, self.project = make_project("archive")
        self.datasource = make_datasource(self.project, self.owner)

        self.sql_dev = User.objects.create_user(username="archsqldev", email="archsqldev@example.com", password="pw123456789")
        OrganizationMembership.objects.create(user=self.sql_dev, organization=self.org, role=OrganizationMembership.Role.MEMBER)
        UserProjectRole.objects.create(user=self.sql_dev, project=self.project, role=UserProjectRole.Role.SQL_DEV)

        self.viewer = User.objects.create_user(username="archviewer", email="archviewer@example.com", password="pw123456789")
        OrganizationMembership.objects.create(user=self.viewer, organization=self.org, role=OrganizationMembership.Role.MEMBER)
        UserProjectRole.objects.create(user=self.viewer, project=self.project, role=UserProjectRole.Role.VIEWER)

        self.qe = QueryExec.objects.create(project=self.project, datasource=self.datasource, prompt="x")

    def auth_as(self, user):
        login = self.client.post("/api/v1/auth/login/", {"username": user.username, "password": "pw123456789"})
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")

    def test_archive_sets_flag_and_timestamp(self):
        self.auth_as(self.sql_dev)
        response = self.client.post(f"/api/v1/query-execs/{self.qe.id}/archive/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["is_archived"])
        self.assertIsNotNone(response.data["archived_at"])

    def test_archiving_twice_is_rejected(self):
        self.qe.is_archived = True
        self.qe.archived_at = "2026-01-01T00:00:00Z"
        self.qe.save()
        self.auth_as(self.sql_dev)
        response = self.client.post(f"/api/v1/query-execs/{self.qe.id}/archive/")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["code"], "already_archived")

    def test_unarchive_clears_flag_and_timestamp(self):
        self.qe.is_archived = True
        self.qe.archived_at = "2026-01-01T00:00:00Z"
        self.qe.save()
        self.auth_as(self.sql_dev)
        response = self.client.post(f"/api/v1/query-execs/{self.qe.id}/unarchive/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(response.data["is_archived"])
        self.assertIsNone(response.data["archived_at"])

    def test_unarchiving_a_non_archived_worksheet_is_rejected(self):
        self.auth_as(self.sql_dev)
        response = self.client.post(f"/api/v1/query-execs/{self.qe.id}/unarchive/")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["code"], "not_archived")

    def test_default_list_excludes_archived(self):
        archived = QueryExec.objects.create(
            project=self.project, datasource=self.datasource, prompt="y", is_archived=True
        )
        self.auth_as(self.sql_dev)
        response = self.client.get(f"/api/v1/projects/{self.project.id}/query-execs/")
        ids = [row["id"] for row in response.data["results"]]
        self.assertIn(self.qe.id, ids)
        self.assertNotIn(archived.id, ids)

    def test_archived_query_param_returns_only_archived(self):
        archived = QueryExec.objects.create(
            project=self.project, datasource=self.datasource, prompt="y", is_archived=True
        )
        self.auth_as(self.sql_dev)
        response = self.client.get(f"/api/v1/projects/{self.project.id}/query-execs/?archived=true")
        ids = [row["id"] for row in response.data["results"]]
        self.assertEqual(ids, [archived.id])

    def test_archived_worksheet_is_not_retrievable(self):
        self.qe.is_archived = True
        self.qe.archived_at = "2026-01-01T00:00:00Z"
        self.qe.save()
        self.auth_as(self.sql_dev)
        response = self.client.get(f"/api/v1/query-execs/{self.qe.id}/")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_archived_worksheet_chat_endpoint_blocked(self):
        self.qe.is_archived = True
        self.qe.archived_at = "2026-01-01T00:00:00Z"
        self.qe.save()
        self.auth_as(self.sql_dev)
        response = self.client.post(f"/api/v1/query-execs/{self.qe.id}/chat/", {"message": "hi"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_viewer_cannot_archive(self):
        self.auth_as(self.viewer)
        response = self.client.post(f"/api/v1/query-execs/{self.qe.id}/archive/")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)


class ApiDatasourceSqlDevTests(TestCase):
    """SQL Dev on an API datasource (API_DATASOURCES.md): the dialect is
    DuckDB, stated to the model with how the tables were built; a database
    datasource's prompts don't change."""

    def setUp(self):
        self.org, self.owner, self.project = make_project("apisql")
        self.api_datasource = DataSource.objects.create(
            project=self.project, db_type=DBType.objects.get(code="rest_api"), name="Shop API", created_by=self.owner
        )
        make_table(self.api_datasource, "orders", schema_name="api")
        self.sql_datasource = make_datasource(self.project, self.owner)
        make_table(self.sql_datasource, "orders")

    def prompt_of(self, mock_generate):
        return mock_generate.call_args.kwargs["prompt"]

    @patch("apps.sqldev.agent.generate_structured")
    def test_chat_prompt_states_duckdb_and_the_flattening(self, mock_generate):
        mock_generate.return_value = {"sql": "SELECT * FROM api.orders", "message": "ok", "warnings": [], "tables": []}
        qe = QueryExec.objects.create(project=self.project, datasource=self.api_datasource, prompt="orders")
        chat_turn(qe)
        prompt = self.prompt_of(mock_generate)
        self.assertIn("Datasource dialect: DuckDB (flattened API data)", prompt)
        self.assertIn("child._parent_row_key = parent._row_key", prompt)

    @patch("apps.sqldev.agent.generate_structured")
    def test_database_prompt_is_unchanged(self, mock_generate):
        mock_generate.return_value = {"sql": "SELECT 1", "message": "ok", "warnings": [], "tables": []}
        qe = QueryExec.objects.create(project=self.project, datasource=self.sql_datasource, prompt="orders")
        chat_turn(qe)
        prompt = self.prompt_of(mock_generate)
        self.assertIn("Datasource dialect: PostgreSQL", prompt)
        self.assertNotIn("_parent_row_key", prompt)

    def test_serializer_reports_the_connector_dialect(self):
        from .serializers import QueryExecSerializer

        api_qe = QueryExec.objects.create(project=self.project, datasource=self.api_datasource)
        sql_qe = QueryExec.objects.create(project=self.project, datasource=self.sql_datasource)
        self.assertEqual(
            (QueryExecSerializer(api_qe).data["dialect_code"], QueryExecSerializer(api_qe).data["dialect_name"]),
            ("duckdb", "DuckDB (flattened API data)"),
        )
        self.assertEqual(QueryExecSerializer(sql_qe).data["dialect_code"], "postgresql")


class SqlLineageTests(TestCase):
    """Table-level lineage of a statement (`sql_lineage.py`)."""

    def setUp(self):
        self.org, self.owner, self.project = make_project("lineage")
        self.datasource = make_datasource(self.project, self.owner)

    def test_extract_skips_ctes_and_duplicates(self):
        from .sql_lineage import extract_table_refs

        sql = (
            "WITH a AS (SELECT * FROM sales.orders), b AS (SELECT * FROM a) "
            "SELECT * FROM b JOIN [dbo].[customers] c ON 1=1 JOIN sales.orders o2 ON 1=1"
        )
        self.assertEqual(extract_table_refs(sql), ["sales.orders", "[dbo].[customers]"])

    def test_qualified_reference_resolves_to_its_schema_only(self):
        from .sql_lineage import resolve_table_refs

        sales_orders = make_table(self.datasource, "orders", schema_name="sales")
        make_table(self.datasource, "orders", schema_name="archive")
        result = resolve_table_refs("SELECT * FROM sales.orders", self.datasource)
        self.assertEqual(result["tables"], [("sales.orders", sales_orders)])

    def test_bare_name_present_in_two_schemas_is_ambiguous_not_guessed(self):
        from .sql_lineage import resolve_table_refs

        make_table(self.datasource, "orders", schema_name="sales")
        make_table(self.datasource, "orders", schema_name="archive")
        result = resolve_table_refs("SELECT * FROM orders", self.datasource)
        self.assertEqual(result, {"tables": [], "unresolved": [], "ambiguous": ["orders"]})

    def test_unknown_table_is_unresolved(self):
        from .sql_lineage import resolve_table_refs

        result = resolve_table_refs("SELECT * FROM nowhere", self.datasource)
        self.assertEqual(result["unresolved"], ["nowhere"])
