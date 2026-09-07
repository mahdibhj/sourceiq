from django.contrib import admin

from .models import AgentChatAttachment, AgentChatMessage, AgentChatSession


class AgentChatAttachmentInline(admin.TabularInline):
    model = AgentChatAttachment
    extra = 0


class AgentChatMessageInline(admin.StackedInline):
    model = AgentChatMessage
    extra = 0


@admin.register(AgentChatSession)
class AgentChatSessionAdmin(admin.ModelAdmin):
    list_display = ("workflow", "datasource", "project", "created_by", "updated_at")
    list_filter = ("project",)
    inlines = (AgentChatMessageInline,)


@admin.register(AgentChatMessage)
class AgentChatMessageAdmin(admin.ModelAdmin):
    list_display = ("session", "role", "created_at")
    list_filter = ("role",)
    inlines = (AgentChatAttachmentInline,)
