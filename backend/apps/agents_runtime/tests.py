from django.test import TestCase

from apps.agents_workspace.models import AgentChatSession
from apps.agents_workspace.tests import make_agent_workflow, make_datasource, make_project

from .models import WorkflowNodeRun, WorkflowRun


def make_workflow_run(prefix="runtime"):
    """A real WorkflowRun against a real WorkflowDefinition/AgentChatSession
    — reuses agents_workspace's own test fixtures rather than duplicating
    them, since a run is meaningless without both."""
    _, user, project = make_project(prefix)
    workflow = make_agent_workflow(project, name=f"{prefix}-workflow")
    datasource = make_datasource(project, user)
    session = AgentChatSession.objects.create(project=project, workflow=workflow, datasource=datasource, created_by=user)
    return WorkflowRun.objects.create(workflow=workflow, session=session)


class WorkflowRunTests(TestCase):
    def test_langgraph_thread_id_derived_from_project_session_and_pk(self):
        # Multi-tenant-safe by construction —
        # never a bare auto-incremented id, always project:session:pk.
        run = make_workflow_run()
        expected = f"{run.workflow.project_id}:{run.session_id}:{run.pk}"
        self.assertEqual(run.langgraph_thread_id, expected)

    def test_two_runs_get_distinct_thread_ids(self):
        first = make_workflow_run("first")
        second = make_workflow_run("second")
        self.assertNotEqual(first.langgraph_thread_id, second.langgraph_thread_id)

    def test_thread_id_is_unique_at_the_db_level(self):
        run = make_workflow_run()
        with self.assertRaises(Exception):
            WorkflowRun.objects.create(
                workflow=run.workflow, session=run.session, langgraph_thread_id=run.langgraph_thread_id
            )

    def test_defaults_to_running_status(self):
        run = make_workflow_run()
        self.assertEqual(run.status, WorkflowRun.Status.RUNNING)

    def test_parent_run_self_reference(self):
        # Used by call_agent sub-workflows — a child run's interrupt() needs
        # to remount and pause the parent, which starts with this FK.
        parent = make_workflow_run("parent")
        child = make_workflow_run("child")
        child.parent_run = parent
        child.save(update_fields=["parent_run"])
        self.assertEqual(parent.child_runs.get(), child)


class WorkflowNodeRunTests(TestCase):
    def test_create_and_defaults(self):
        run = make_workflow_run()
        node_run = WorkflowNodeRun.objects.create(run=run, node_label="Extract Line Items", node_type="get_answer")
        self.assertEqual(node_run.status, WorkflowNodeRun.Status.RUNNING)
        self.assertIsNone(node_run.loop_index)
        self.assertEqual(list(run.node_runs.all()), [node_run])

    def test_loop_index_set_for_a_for_each_iteration(self):
        run = make_workflow_run()
        node_run = WorkflowNodeRun.objects.create(run=run, node_label="Per-item summary", node_type="get_answer", loop_index=2)
        self.assertEqual(node_run.loop_index, 2)

    def test_deleting_run_cascades_to_its_node_runs(self):
        run = make_workflow_run()
        WorkflowNodeRun.objects.create(run=run, node_label="Step", node_type="get_answer")
        run.delete()
        self.assertEqual(WorkflowNodeRun.objects.count(), 0)
