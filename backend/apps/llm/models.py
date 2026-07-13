from django.conf import settings
from django.db import models

from apps.projects.models import Project
from config.encryption import EncryptedTextField

DEFAULT_MODELS = {
    "claude": "claude-sonnet-4-5",
    "chatgpt": "gpt-4o",
}


class LLMProviderConfig(models.Model):
    class Provider(models.TextChoices):
        CLAUDE = "claude", "Claude (Anthropic)"
        CHATGPT = "chatgpt", "ChatGPT (OpenAI)"
        AZURE_OPENAI = "azure_openai", "Azure OpenAI"

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="llm_provider_configs")
    provider = models.CharField(max_length=20, choices=Provider.choices)
    api_key_encrypted = EncryptedTextField()
    default_model = models.CharField(max_length=100, blank=True, default="")
    # Azure OpenAI-only fields — its client needs more than an API key + model
    # name (AZURE_OPENAI.md §2/§3.1): the resource's endpoint URL, the
    # deployment name (Azure calls a deployment, not a model, directly), and
    # the date-stamped API version Azure versions independently of OpenAI's own.
    azure_endpoint = models.CharField(max_length=255, blank=True, default="")
    azure_deployment = models.CharField(max_length=255, blank=True, default="")
    azure_api_version = models.CharField(max_length=20, blank=True, default="")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("project", "provider")

    def __str__(self):
        return f"{self.project} · {self.get_provider_display()}"

    def resolved_model(self):
        if self.provider == self.Provider.AZURE_OPENAI:
            return self.azure_deployment
        return self.default_model or DEFAULT_MODELS[self.provider]


class LLMCallLog(models.Model):
    class Status(models.TextChoices):
        SUCCESS = "success", "Success"
        FAILURE = "failure", "Failure"

    class ScopeType(models.TextChoices):
        DATASOURCE = "datasource", "Datasource"
        TABLE = "table", "Table"
        COLUMN = "column", "Column"
        DOCUMENT = "document", "Document"
        # Distinct from DOCUMENT (a project-level business document, apps.kpis):
        # this is a datasource's own documentation, apps.knowledge.
        DS_DOCUMENT = "ds_document", "Datasource document"
        KPI = "kpi", "KPI"
        PROJECT = "project", "Project"
        QUERY_EXEC = "query_exec", "Query exec"
        WORKFLOW_NODE = "workflow_node", "Workflow node"
        # Distinct from WORKFLOW_NODE — that one
        # already means "AI-assisted config suggestion for a node" (the
        # "chat with AI" popover); this is a real Get Answer execution, a
        # different kind of event for the AI Logs audit trail even though
        # both happen to be scoped to a workflow node.
        GET_ANSWER = "get_answer", "Get Answer"
        # An autonomous-agent planning call (AUTONOMOUS_AGENT.md, N1) —
        # the LLM proposes a plan that becomes a WorkflowDefinition. A distinct
        # audit event from a plain Get Answer even though both call the LLM.
        AGENT_PLAN = "agent_plan", "Agent plan"
        # The perception step's optional relevance narrowing (AUTONOMOUS_AGENT.md
        # §4.1) — the LLM picks which catalog tables matter for an objective.
        AGENT_PERCEPTION = "agent_perception", "Agent perception"
        # An LLM call inside an autonomous reasoning loop (N2) — the per-turn
        # decision and any get_answer action. `workflow_run_id` links it to the
        # autonomous WorkflowRun for per-run cost.
        AGENT_AUTONOMOUS = "agent_autonomous", "Agent autonomous"

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="llm_call_logs")
    task_name = models.CharField(max_length=100)
    provider = models.CharField(max_length=20, choices=LLMProviderConfig.Provider.choices)
    model = models.CharField(max_length=100, blank=True, default="")
    scope_type = models.CharField(max_length=20, choices=ScopeType.choices, blank=True, default="")
    scope_id = models.IntegerField(null=True, blank=True)
    prompt = models.TextField()
    response = models.TextField(blank=True, default="")
    status = models.CharField(max_length=10, choices=Status.choices)
    error_message = models.TextField(blank=True, default="")
    prompt_tokens = models.IntegerField(null=True, blank=True)
    completion_tokens = models.IntegerField(null=True, blank=True)
    duration_ms = models.IntegerField(null=True, blank=True)
    # The agents_runtime WorkflowRun this call belongs to, if any — a bare id
    # (like scope_id), not an FK, so `llm` stays independent of `agents_runtime`.
    # Lets cost be aggregated per run (Ops console), not just per agent. Null for
    # calls outside a run (planning/perception, config suggestions, etc.).
    workflow_run_id = models.IntegerField(null=True, blank=True)
    triggered_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["project", "task_name"]),
            models.Index(fields=["project", "scope_type", "scope_id"]),
            models.Index(fields=["workflow_run_id"]),
        ]

    def __str__(self):
        return f"{self.task_name} ({self.provider}) — {self.status}"
