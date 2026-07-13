from urllib.parse import urlsplit

from django.conf import settings
from rest_framework import serializers

from .models import LLMCallLog, LLMProviderConfig
from .scope_resolver import resolve_scope


class LLMProviderConfigSerializer(serializers.ModelSerializer):
    api_key = serializers.CharField(write_only=True, required=False, allow_blank=True)
    has_key = serializers.SerializerMethodField()

    class Meta:
        model = LLMProviderConfig
        fields = (
            "id",
            "project",
            "provider",
            "api_key",
            "has_key",
            "default_model",
            "azure_endpoint",
            "azure_deployment",
            "azure_api_version",
            "is_active",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "project", "created_at", "updated_at")

    def get_has_key(self, obj):
        return bool(obj.api_key_encrypted)

    def validate_azure_endpoint(self, value):
        """The URL the worker POSTs prompts *and the stored API key* to. Left
        free, it was a server-side request to anywhere (`http://redis:6379`,
        the cloud metadata address) and a way to send the key to a server of
        one's choosing. Only https on an Azure OpenAI host suffix
        (`LLM_AZURE_ENDPOINT_SUFFIXES`, e.g. an APIM gateway, can extend it)."""
        value = (value or "").strip()
        if not value:
            return value
        parts = urlsplit(value)
        host = (parts.hostname or "").lower()
        if parts.scheme != "https" or not host or parts.username or parts.password:
            raise serializers.ValidationError("Use the https:// endpoint of your Azure OpenAI resource.")
        suffixes = getattr(settings, "LLM_AZURE_ENDPOINT_SUFFIXES", ())
        if not any(host.endswith(suffix) for suffix in suffixes):
            raise serializers.ValidationError(
                f"{host} is not an Azure OpenAI host ({', '.join('*' + s for s in suffixes)}). "
                "An operator can allow another suffix with LLM_AZURE_ENDPOINT_SUFFIXES."
            )
        return value

    def create(self, validated_data):
        api_key = validated_data.pop("api_key", "")
        return LLMProviderConfig.objects.create(api_key_encrypted=api_key, **validated_data)

    def update(self, instance, validated_data):
        api_key = validated_data.pop("api_key", None)
        if api_key:
            instance.api_key_encrypted = api_key
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()
        return instance


class LLMCallLogSerializer(serializers.ModelSerializer):
    triggered_by_username = serializers.CharField(source="triggered_by.username", read_only=True, default=None)
    # scope_name/scope_url are resolved fresh on every read from the real
    # target row (never cached on the log itself) — a log outlives the thing
    # it describes, and a stale cached name would silently drift from a
    # rename or go dangling after a delete either way. See scope_resolver.py.
    scope_name = serializers.SerializerMethodField()
    scope_url = serializers.SerializerMethodField()

    class Meta:
        model = LLMCallLog
        fields = (
            "id",
            "task_name",
            "provider",
            "model",
            "scope_type",
            "scope_id",
            "scope_name",
            "scope_url",
            "prompt",
            "response",
            "status",
            "error_message",
            "prompt_tokens",
            "completion_tokens",
            "duration_ms",
            "triggered_by_username",
            "created_at",
        )
        read_only_fields = fields

    def get_scope_name(self, obj):
        return self._resolved_scope(obj)[0]

    def get_scope_url(self, obj):
        return self._resolved_scope(obj)[1]

    def _resolved_scope(self, obj):
        # resolve_scope does a DB lookup — cache the one call per instance so
        # scope_name/scope_url (both SerializerMethodFields) don't each pay
        # for it separately.
        if not hasattr(obj, "_resolved_scope_cache"):
            obj._resolved_scope_cache = resolve_scope(obj)
        return obj._resolved_scope_cache
