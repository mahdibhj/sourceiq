from django.urls import path

from .views import (
    AgentChatAnswerView,
    AgentChatMessageView,
    AgentChatSessionDetailViewSet,
    AgentChatSessionsViewSet,
    AgentListView,
    ExecuteQueryResultView,
    GetAnswerResultView,
)

agent_list = AgentListView.as_view()
session_list = AgentChatSessionsViewSet.as_view({"get": "list", "post": "create"})
session_detail = AgentChatSessionDetailViewSet.as_view({"get": "retrieve", "delete": "destroy"})

urlpatterns = [
    path("projects/<int:project_id>/agents-workspace/agents/", agent_list, name="project-agent-workspace-agents"),
    path("projects/<int:project_id>/agents-workspace/sessions/", session_list, name="project-agent-chat-sessions"),
    path("agents-workspace/sessions/<int:pk>/", session_detail, name="agent-chat-session-detail"),
    path(
        "agents-workspace/sessions/<int:pk>/messages/",
        AgentChatMessageView.as_view(),
        name="agent-chat-session-messages",
    ),
    path(
        "agents-workspace/sessions/<int:pk>/messages/<int:message_id>/get-answer/<int:node_id>/",
        GetAnswerResultView.as_view(),
        name="agent-chat-get-answer-result",
    ),
    path(
        "agents-workspace/sessions/<int:pk>/messages/<int:message_id>/execute-query/<int:node_id>/",
        ExecuteQueryResultView.as_view(),
        name="agent-chat-execute-query-result",
    ),
    path(
        "agents-workspace/sessions/<int:pk>/answer/",
        AgentChatAnswerView.as_view(),
        name="agent-chat-answer",
    ),
]
