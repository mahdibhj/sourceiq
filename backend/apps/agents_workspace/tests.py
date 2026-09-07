import threading
import time
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, TransactionTestCase
from rest_framework import status
from rest_framework.test import APIClient, APITestCase

from apps.agents_studio.models import WorkflowDefinition, WorkflowEdge, WorkflowNode
from apps.catalog.models import DsColumn, DsTable
from apps.datasources.models import DataSource, DBType
from apps.llm.client import LLMError
from apps.organizations.models import Organization, OrganizationMembership
from apps.projects.models import Project, UserProjectRole

from .models import AgentChatSession


def make_project(prefix="acme", role=UserProjectRole.Role.ARCHITECT):
    org = Organization.objects.create(name="Acme Corp", slug=f"{prefix}-corp")
    user = User.objects.create_user(username=f"{prefix}user", email=f"{prefix}user@example.com", password="pw123456789")
    OrganizationMembership.objects.create(user=user, organization=org, role=OrganizationMembership.Role.OWNER)
    project = Project.objects.create(organization=org, name="Warehouse", owner=user)
    UserProjectRole.objects.create(user=user, project=project, role=role)
    return org, user, project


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


def make_agent_workflow(project, name="Agent", status=WorkflowDefinition.Status.ACTIVE, trigger_type="explore_data_source"):
    """A WorkflowDefinition with a single Prompt node — active + Explore Data
    Source by default, i.e. a valid "Agent" per _agent_queryset. Pass a
    different `status`/`trigger_type` to build an *invalid* one for negative
    tests. `trigger_type=""` builds a Prompt node with an empty `config`
    (no `trigger_type` key at all) — the legacy pre-`defaultConfigForNewNode`
    shape, which must still count as Explore Data Source."""
    workflow = WorkflowDefinition.objects.create(project=project, name=name, status=status)
    if trigger_type is not None:
        config = {} if trigger_type == "" else {"trigger_type": trigger_type}
        WorkflowNode.objects.create(workflow=workflow, node_type=WorkflowNode.NodeType.PROMPT, config=config)
    return workflow


class AgentListApiTests(APITestCase):
    def setUp(self):
        self.org, self.user, self.project = make_project("agentlist")
        self.client.force_authenticate(self.user)
        self.url = f"/api/v1/projects/{self.project.id}/agents-workspace/agents/"

    def test_lists_active_explore_data_source_agent(self):
        agent = make_agent_workflow(self.project, name="Revenue Explorer")
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual([a["id"] for a in response.data], [agent.id])

    def test_excludes_draft_workflow(self):
        make_agent_workflow(self.project, status=WorkflowDefinition.Status.DRAFT)
        response = self.client.get(self.url)
        self.assertEqual(response.data, [])

    def test_lists_active_agent_with_missing_trigger_type_as_legacy_default(self):
        # Real bug hit in the field: a Prompt node saved before
        # defaultConfigForNewNode existed (or never re-touched since) has
        # config == {}, no trigger_type key at all. The inspector already
        # displays "Explore Data Source" as that dropdown's default, so the
        # backend must treat a missing trigger_type the same way, not just an
        # exact string match.
        agent = make_agent_workflow(self.project, name="Legacy Agent", trigger_type="")
        response = self.client.get(self.url)
        self.assertEqual([a["id"] for a in response.data], [agent.id])

    def test_excludes_workflow_with_sql_dev_prompt_type(self):
        make_agent_workflow(self.project, trigger_type="sql_dev")
        response = self.client.get(self.url)
        self.assertEqual(response.data, [])

    def test_excludes_workflow_without_any_prompt_node(self):
        make_agent_workflow(self.project, trigger_type=None)
        response = self.client.get(self.url)
        self.assertEqual(response.data, [])

    def test_excludes_workflow_from_another_project(self):
        _, _, other_project = make_project("agentlistother")
        make_agent_workflow(other_project)
        response = self.client.get(self.url)
        self.assertEqual(response.data, [])


class AgentChatSessionApiTests(APITestCase):
    def setUp(self):
        self.org, self.user, self.project = make_project("chatsession")
        self.client.force_authenticate(self.user)
        self.agent = make_agent_workflow(self.project)
        self.datasource = make_datasource(self.project, self.user)
        self.list_url = f"/api/v1/projects/{self.project.id}/agents-workspace/sessions/"

    def test_create_session(self):
        response = self.client.post(
            self.list_url, {"workflow": self.agent.id, "datasource": self.datasource.id}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(response.data["workflow"], self.agent.id)
        self.assertEqual(response.data["datasource_name"], self.datasource.name)
        self.assertEqual(response.data["messages"], [])
        self.assertEqual(AgentChatSession.objects.count(), 1)
        # Every session runs the LangGraph engine.
        self.assertEqual(AgentChatSession.objects.get().engine_version, AgentChatSession.EngineVersion.LANGGRAPH)

    def test_create_session_always_uses_the_langgraph_engine(self):
        # The old AGENTS_ENGINE_DEFAULT_VERSION toggle is gone — a session is
        # always created on LangGraph, regardless of any leftover env value.
        with self.settings(AGENTS_ENGINE_DEFAULT_VERSION="legacy"):
            response = self.client.post(
                self.list_url, {"workflow": self.agent.id, "datasource": self.datasource.id}, format="json"
            )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(AgentChatSession.objects.get().engine_version, AgentChatSession.EngineVersion.LANGGRAPH)

    def test_create_session_rejects_non_agent_workflow(self):
        not_an_agent = make_agent_workflow(self.project, name="Draft one", status=WorkflowDefinition.Status.DRAFT)
        response = self.client.post(
            self.list_url, {"workflow": not_an_agent.id, "datasource": self.datasource.id}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(AgentChatSession.objects.count(), 0)

    def test_create_session_rejects_datasource_from_another_project(self):
        _, other_user, other_project = make_project("chatsessionother")
        other_datasource = make_datasource(other_project, other_user)
        response = self.client.post(
            self.list_url, {"workflow": self.agent.id, "datasource": other_datasource.id}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(AgentChatSession.objects.count(), 0)

    def test_list_and_retrieve_session(self):
        session = AgentChatSession.objects.create(
            project=self.project, workflow=self.agent, datasource=self.datasource, created_by=self.user
        )
        response = self.client.get(self.list_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)

        detail_response = self.client.get(f"/api/v1/agents-workspace/sessions/{session.id}/")
        self.assertEqual(detail_response.status_code, status.HTTP_200_OK)
        self.assertEqual(detail_response.data["id"], session.id)

    def test_delete_session(self):
        session = AgentChatSession.objects.create(
            project=self.project, workflow=self.agent, datasource=self.datasource, created_by=self.user
        )
        response = self.client.delete(f"/api/v1/agents-workspace/sessions/{session.id}/")
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertEqual(AgentChatSession.objects.count(), 0)

    def test_viewer_cannot_create_session(self):
        _, viewer, viewer_project = make_project("chatsessionviewer", role=UserProjectRole.Role.VIEWER)
        agent = make_agent_workflow(viewer_project)
        datasource = make_datasource(viewer_project, viewer)
        self.client.force_authenticate(viewer)
        response = self.client.post(
            f"/api/v1/projects/{viewer_project.id}/agents-workspace/sessions/",
            {"workflow": agent.id, "datasource": datasource.id},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)


class LegacyAgentCrossProjectApiTests(APITestCase):
    """Status.LEGACY — a superuser-only status
    meaning a workflow is a platform-wide default agent, visible and usable
    from *every* project, in every organization, not just the one that owns
    it. Covers both halves: _agent_queryset unions it in regardless of
    project, and AgentChatSessionsViewSet.create allows starting a session
    against it from a project — and org — it doesn't belong to (while still
    requiring the datasource itself to belong to the requesting project)."""

    def setUp(self):
        self.owner_org, self.owner_user, self.owner_project = make_project("legacyowner")
        self.legacy_agent = make_agent_workflow(
            self.owner_project, name="Global Agent", status=WorkflowDefinition.Status.LEGACY
        )
        self.other_org, self.other_user, self.other_project = make_project("legacyother")
        self.other_datasource = make_datasource(self.other_project, self.other_user)
        self.client.force_authenticate(self.other_user)

    def test_legacy_agent_from_another_org_is_listed(self):
        response = self.client.get(f"/api/v1/projects/{self.other_project.id}/agents-workspace/agents/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn(self.legacy_agent.id, [a["id"] for a in response.data])

    def test_legacy_agent_still_requires_valid_prompt_trigger_type(self):
        make_agent_workflow(
            self.owner_project, name="Global SQL Dev", status=WorkflowDefinition.Status.LEGACY, trigger_type="sql_dev"
        )
        response = self.client.get(f"/api/v1/projects/{self.other_project.id}/agents-workspace/agents/")
        self.assertEqual([a["name"] for a in response.data], ["Global Agent"])

    def test_create_session_with_legacy_agent_from_another_org(self):
        response = self.client.post(
            f"/api/v1/projects/{self.other_project.id}/agents-workspace/sessions/",
            {"workflow": self.legacy_agent.id, "datasource": self.other_datasource.id},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        session = AgentChatSession.objects.get(pk=response.data["id"])
        self.assertEqual(session.project, self.other_project)
        self.assertEqual(session.workflow, self.legacy_agent)

    def test_create_session_still_rejects_non_legacy_agent_from_another_project(self):
        active_elsewhere = make_agent_workflow(self.owner_project, name="Not shared")
        response = self.client.post(
            f"/api/v1/projects/{self.other_project.id}/agents-workspace/sessions/",
            {"workflow": active_elsewhere.id, "datasource": self.other_datasource.id},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_create_session_still_rejects_datasource_from_another_project_for_legacy_agent(self):
        owner_datasource = make_datasource(self.owner_project, self.owner_user)
        response = self.client.post(
            f"/api/v1/projects/{self.other_project.id}/agents-workspace/sessions/",
            {"workflow": self.legacy_agent.id, "datasource": owner_datasource.id},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class AgentChatMessageApiTests(APITestCase):
    def setUp(self):
        self.org, self.user, self.project = make_project("chatmessage")
        self.client.force_authenticate(self.user)
        self.agent = make_agent_workflow(self.project)
        self.datasource = make_datasource(self.project, self.user)
        self.session = AgentChatSession.objects.create(
            project=self.project, workflow=self.agent, datasource=self.datasource, created_by=self.user
        )
        self.url = f"/api/v1/agents-workspace/sessions/{self.session.id}/messages/"

    def test_send_text_message_gets_a_stub_assistant_reply(self):
        response = self.client.post(self.url, {"content": "What drove the Q1 spike?"}, format="multipart")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(response.data["user_message"]["content"], "What drove the Q1 spike?")
        self.assertEqual(response.data["user_message"]["role"], "user")
        self.assertEqual(response.data["assistant_message"]["role"], "assistant")
        self.assertIn("doesn't produce a chat reply", response.data["assistant_message"]["content"])
        self.assertEqual(self.session.messages.count(), 2)

    def test_send_message_with_attachment(self):
        upload = SimpleUploadedFile("notes.txt", b"hello world", content_type="text/plain")
        response = self.client.post(
            self.url, {"content": "see attached", "files": [upload]}, format="multipart"
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        attachments = response.data["user_message"]["attachments"]
        self.assertEqual(len(attachments), 1)
        self.assertEqual(attachments[0]["original_filename"], "notes.txt")

    def test_rejects_empty_message_with_no_attachment(self):
        response = self.client.post(self.url, {"content": ""}, format="multipart")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(self.session.messages.count(), 0)

    def test_attachment_only_message_is_allowed(self):
        upload = SimpleUploadedFile("notes.txt", b"hello world", content_type="text/plain")
        response = self.client.post(self.url, {"files": [upload]}, format="multipart")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)

    def test_sending_a_message_bumps_session_updated_at(self):
        original_updated_at = self.session.updated_at
        self.client.post(self.url, {"content": "hi"}, format="multipart")
        self.session.refresh_from_db()
        self.assertGreater(self.session.updated_at, original_updated_at)


class AgentChatAnswerApiTests(APITestCase):
    """The answer endpoint that resumes a paused run (an
    ask_user), validating the run belongs to the session and is paused."""

    def setUp(self):
        from apps.agents_runtime.models import WorkflowRun

        self.org, self.user, self.project = make_project("chatanswer")
        self.client.force_authenticate(self.user)
        self.agent = make_agent_workflow(self.project)
        self.datasource = make_datasource(self.project, self.user)
        self.session = AgentChatSession.objects.create(
            project=self.project, workflow=self.agent, datasource=self.datasource, created_by=self.user
        )
        self.run = WorkflowRun.objects.create(workflow=self.agent, session=self.session, status=WorkflowRun.Status.PAUSED)
        self.url = f"/api/v1/agents-workspace/sessions/{self.session.id}/answer/"

    @patch("apps.agents_realtime.tasks.resume_workflow_task.delay")
    def test_answering_a_paused_run_dispatches_the_resume(self, delay):
        response = self.client.post(self.url, {"run_id": self.run.id, "answer": "orders"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        delay.assert_called_once_with(self.run.id, {"answer": "orders"})

    @patch("apps.agents_realtime.tasks.resume_workflow_task.delay")
    def test_answering_a_run_thats_not_paused_is_rejected(self, delay):
        from apps.agents_runtime.models import WorkflowRun

        self.run.status = WorkflowRun.Status.COMPLETED
        self.run.save(update_fields=["status"])
        response = self.client.post(self.url, {"run_id": self.run.id, "answer": "x"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        delay.assert_not_called()

    @patch("apps.agents_realtime.tasks.resume_workflow_task.delay")
    def test_answering_a_run_from_another_session_is_404(self, delay):
        from apps.agents_runtime.models import WorkflowRun

        other_session = AgentChatSession.objects.create(
            project=self.project, workflow=self.agent, datasource=self.datasource, created_by=self.user
        )
        other_run = WorkflowRun.objects.create(workflow=self.agent, session=other_session, status=WorkflowRun.Status.PAUSED)
        response = self.client.post(self.url, {"run_id": other_run.id, "answer": "x"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        delay.assert_not_called()


class AgentChatDispatchApiTests(APITestCase):
    """Covers that sending a message really does dispatch Get Answer
    execution to Celery, rather than silently dropping the work —
    `AgentChatMessageView.post` doesn't run the workflow in-request. Mocks `.delay`
    directly — same pattern `apps.kpis.tests` uses for its own task-dispatch
    assertions — so this only proves the dispatch call happens with the
    right arguments, not that Celery itself works (that's Celery's own
    concern, not this app's)."""

    def setUp(self):
        self.org, self.user, self.project = make_project("dispatch")
        self.client.force_authenticate(self.user)
        self.agent = make_agent_workflow(self.project)
        self.datasource = make_datasource(self.project, self.user)
        self.session = AgentChatSession.objects.create(
            project=self.project, workflow=self.agent, datasource=self.datasource, created_by=self.user
        )

    @patch("apps.agents_workspace.views.run_get_answers_for_message_task.delay")
    def test_sending_a_message_dispatches_get_answer_execution_and_returns_immediately(self, mock_delay):
        send_url = f"/api/v1/agents-workspace/sessions/{self.session.id}/messages/"
        response = self.client.post(send_url, {"content": "hi"}, format="multipart")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        message_id = response.data["user_message"]["id"]
        assistant_message_id = response.data["assistant_message"]["id"]
        mock_delay.assert_called_once_with(self.session.id, message_id, assistant_message_id)
