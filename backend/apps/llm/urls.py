from django.urls import path

from .views import (
    LLMCallLogFilterOptionsView,
    LLMCallLogViewSet,
    LLMProviderConfigDetailViewSet,
    LLMProviderConfigViewSet,
)

project_llm_configs = LLMProviderConfigViewSet.as_view({"get": "list", "post": "create"})
llm_config_detail = LLMProviderConfigDetailViewSet.as_view({"patch": "partial_update", "delete": "destroy"})
project_llm_logs = LLMCallLogViewSet.as_view({"get": "list"})

urlpatterns = [
    path("projects/<int:project_id>/llm-configs/", project_llm_configs, name="project-llm-configs"),
    path("llm-configs/<int:pk>/", llm_config_detail, name="llm-config-detail"),
    path("projects/<int:project_id>/llm-logs/", project_llm_logs, name="project-llm-logs"),
    path(
        "projects/<int:project_id>/llm-logs/filter-options/",
        LLMCallLogFilterOptionsView.as_view(),
        name="project-llm-logs-filter-options",
    ),
]
