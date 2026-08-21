from django.urls import path

from .views import (
    AgentCharterEvalCasesViewSet,
    AgentChartersViewSet,
    AgentEscalationsView,
    AgentTestCasesViewSet,
    AgentToolsView,
    AutonomousRunCancelView,
    AutonomousRunResumeView,
    AutonomousRunTraceView,
    CreateFromTemplateView,
    PlanAgentView,
    WorkflowDefinitionDetailViewSet,
    WorkflowDefinitionsViewSet,
    WorkflowDuplicateView,
    WorkflowTemplatesView,
    WorkflowGraphValidateView,
    WorkflowGraphView,
    WorkflowNodeAnswerStructureSuggestionView,
    WorkflowNodeConfigSuggestionView,
    WorkflowRunCancelView,
    WorkflowRunsView,
    WorkflowRunTraceView,
    WorkflowSecretsViewSet,
    WorkflowTestRunView,
    WorkflowVersionDetailView,
    WorkflowVersionRestoreView,
    WorkflowVersionsView,
)

workflow_list = WorkflowDefinitionsViewSet.as_view({"get": "list", "post": "create"})
workflow_detail = WorkflowDefinitionDetailViewSet.as_view({"get": "retrieve", "patch": "partial_update", "delete": "destroy"})
test_case_list = AgentTestCasesViewSet.as_view({"get": "list", "post": "create"})
test_case_detail = AgentTestCasesViewSet.as_view({"patch": "partial_update", "put": "update", "delete": "destroy"})
test_case_run = AgentTestCasesViewSet.as_view({"post": "run"})
secret_list = WorkflowSecretsViewSet.as_view({"get": "list", "post": "create"})
secret_detail = WorkflowSecretsViewSet.as_view({"patch": "partial_update", "delete": "destroy"})
charter_list = AgentChartersViewSet.as_view({"get": "list", "post": "create"})
charter_detail = AgentChartersViewSet.as_view({"get": "retrieve", "patch": "partial_update", "delete": "destroy"})
charter_versions = AgentChartersViewSet.as_view({"get": "versions"})
charter_run = AgentChartersViewSet.as_view({"post": "run"})
charter_runs = AgentChartersViewSet.as_view({"get": "runs"})
eval_case_list = AgentCharterEvalCasesViewSet.as_view({"get": "list", "post": "create"})
eval_case_detail = AgentCharterEvalCasesViewSet.as_view({"patch": "partial_update", "put": "update", "delete": "destroy"})
eval_case_run = AgentCharterEvalCasesViewSet.as_view({"post": "run"})
eval_case_run_all = AgentCharterEvalCasesViewSet.as_view({"post": "run_all"})

urlpatterns = [
    path("projects/<int:project_id>/agent-workflows/", workflow_list, name="project-agent-workflows"),
    path(
        "projects/<int:project_id>/agent-workflow-templates/",
        WorkflowTemplatesView.as_view(),
        name="project-agent-workflow-templates",
    ),
    path(
        "projects/<int:project_id>/agent-workflow-templates/<int:template_id>/create/",
        CreateFromTemplateView.as_view(),
        name="project-agent-workflow-template-create",
    ),
    path("projects/<int:project_id>/plan-agent/", PlanAgentView.as_view(), name="project-plan-agent"),
    path("projects/<int:project_id>/agent-secrets/", secret_list, name="project-agent-secrets"),
    path("projects/<int:project_id>/agent-secrets/<int:pk>/", secret_detail, name="project-agent-secret-detail"),
    path("projects/<int:project_id>/agent-tools/", AgentToolsView.as_view(), name="project-agent-tools"),
    path("projects/<int:project_id>/agent-charters/", charter_list, name="project-agent-charters"),
    path("projects/<int:project_id>/agent-charters/<int:pk>/", charter_detail, name="project-agent-charter-detail"),
    path(
        "projects/<int:project_id>/agent-charters/<int:pk>/versions/",
        charter_versions,
        name="project-agent-charter-versions",
    ),
    path("projects/<int:project_id>/agent-charters/<int:pk>/run/", charter_run, name="project-agent-charter-run"),
    path("projects/<int:project_id>/agent-charters/<int:pk>/runs/", charter_runs, name="project-agent-charter-runs"),
    path(
        "projects/<int:project_id>/agent-charters/<int:charter_pk>/eval-cases/",
        eval_case_list,
        name="project-agent-charter-eval-cases",
    ),
    path(
        "projects/<int:project_id>/agent-charters/<int:charter_pk>/eval-cases/run-all/",
        eval_case_run_all,
        name="project-agent-charter-eval-cases-run-all",
    ),
    path(
        "projects/<int:project_id>/agent-charters/<int:charter_pk>/eval-cases/<int:pk>/",
        eval_case_detail,
        name="project-agent-charter-eval-case-detail",
    ),
    path(
        "projects/<int:project_id>/agent-charters/<int:charter_pk>/eval-cases/<int:pk>/run/",
        eval_case_run,
        name="project-agent-charter-eval-case-run",
    ),
    path("projects/<int:project_id>/agent-escalations/", AgentEscalationsView.as_view(), name="project-agent-escalations"),
    path(
        "projects/<int:project_id>/agent-runs/<int:run_id>/cancel/",
        AutonomousRunCancelView.as_view(),
        name="project-agent-run-cancel",
    ),
    path(
        "projects/<int:project_id>/agent-runs/<int:run_id>/resume/",
        AutonomousRunResumeView.as_view(),
        name="project-agent-run-resume",
    ),
    path(
        "projects/<int:project_id>/agent-runs/<int:run_id>/trace/",
        AutonomousRunTraceView.as_view(),
        name="project-agent-run-trace",
    ),
    path("agent-workflows/<int:pk>/", workflow_detail, name="agent-workflow-detail"),
    path("agent-workflows/<int:pk>/graph/", WorkflowGraphView.as_view(), name="agent-workflow-graph"),
    path(
        "agent-workflows/<int:pk>/graph/validate/",
        WorkflowGraphValidateView.as_view(),
        name="agent-workflow-graph-validate",
    ),
    path(
        "agent-workflows/<int:pk>/suggest-node-config/",
        WorkflowNodeConfigSuggestionView.as_view(),
        name="agent-workflow-suggest-node-config",
    ),
    path(
        "agent-workflows/<int:pk>/suggest-answer-structure/",
        WorkflowNodeAnswerStructureSuggestionView.as_view(),
        name="agent-workflow-suggest-answer-structure",
    ),
    path("agent-workflows/<int:pk>/duplicate/", WorkflowDuplicateView.as_view(), name="agent-workflow-duplicate"),
    path("agent-workflows/<int:pk>/test-run/", WorkflowTestRunView.as_view(), name="agent-workflow-test-run"),
    path("agent-workflows/<int:pk>/runs/", WorkflowRunsView.as_view(), name="agent-workflow-runs"),
    path("agent-workflows/<int:workflow_pk>/test-cases/", test_case_list, name="agent-workflow-test-cases"),
    path("agent-workflows/<int:workflow_pk>/test-cases/<int:pk>/", test_case_detail, name="agent-workflow-test-case-detail"),
    path("agent-workflows/<int:workflow_pk>/test-cases/<int:pk>/run/", test_case_run, name="agent-workflow-test-case-run"),
    path(
        "agent-workflows/<int:pk>/runs/<int:run_id>/trace/",
        WorkflowRunTraceView.as_view(),
        name="agent-workflow-run-trace",
    ),
    path(
        "agent-workflows/<int:pk>/runs/<int:run_id>/cancel/",
        WorkflowRunCancelView.as_view(),
        name="agent-workflow-run-cancel",
    ),
    path("agent-workflows/<int:pk>/versions/", WorkflowVersionsView.as_view(), name="agent-workflow-versions"),
    path(
        "agent-workflows/<int:pk>/versions/<int:version_id>/",
        WorkflowVersionDetailView.as_view(),
        name="agent-workflow-version-detail",
    ),
    path(
        "agent-workflows/<int:pk>/versions/<int:version_id>/restore/",
        WorkflowVersionRestoreView.as_view(),
        name="agent-workflow-version-restore",
    ),
]
