from datetime import timedelta
from unittest.mock import MagicMock, patch

import httpx
import openai
from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from rest_framework import status
from rest_framework.test import APITestCase

from apps.organizations.models import Organization, OrganizationMembership
from apps.projects.models import Project, UserProjectRole

from .client import (
    LLMError,
    _call_azure_openai,
    _call_chatgpt,
    _call_claude,
    _strip_code_fence,
    _stream_claude,
    _stream_openai_compatible,
    generate_structured,
    generate_text_stream,
)
from .models import LLMCallLog, LLMProviderConfig
from .scope_resolver import resolve_scope


def make_project(prefix="acme"):
    org = Organization.objects.create(name="Acme Corp", slug=f"{prefix}-corp")
    owner = User.objects.create_user(
        username=f"{prefix}owner", email=f"{prefix}owner@example.com", password="pw123456789"
    )
    OrganizationMembership.objects.create(user=owner, organization=org, role=OrganizationMembership.Role.OWNER)
    project = Project.objects.create(organization=org, name="Warehouse", owner=owner)
    UserProjectRole.objects.create(user=owner, project=project, role=UserProjectRole.Role.OWNER)
    return org, owner, project


class StripCodeFenceTests(SimpleTestCase):
    def test_plain_json_untouched(self):
        self.assertEqual(_strip_code_fence('{"a": 1}'), '{"a": 1}')

    def test_fenced_with_json_tag_and_closing_fence(self):
        self.assertEqual(_strip_code_fence('```json\n{"a": 1}\n```'), '{"a": 1}')

    def test_fenced_without_language_tag(self):
        self.assertEqual(_strip_code_fence('```\n{"a": 1}\n```'), '{"a": 1}')

    def test_fenced_without_closing_fence(self):
        # The response got cut off, or the model just never closed it —
        # still usable, only the opening fence needs to go.
        self.assertEqual(_strip_code_fence('```json\n{"a": 1}'), '{"a": 1}')

    def test_fenced_uppercase_language_tag(self):
        self.assertEqual(_strip_code_fence('```JSON\n{"a": 1}\n```'), '{"a": 1}')

    def test_fenced_single_line_no_newline(self):
        self.assertEqual(_strip_code_fence('```json{"a": 1}```'), '{"a": 1}')

    def test_fence_with_surrounding_whitespace(self):
        self.assertEqual(_strip_code_fence('  \n```json\n{"a": 1}\n```  \n'), '{"a": 1}')


class GenerateStructuredTests(TestCase):
    def setUp(self):
        _, self.owner, self.project = make_project("gen")

    @patch("apps.llm.client._call_claude")
    def test_success_logs_and_returns_parsed_json(self, mock_call):
        LLMProviderConfig.objects.create(
            project=self.project, provider=LLMProviderConfig.Provider.CLAUDE, api_key_encrypted="sk-fake"
        )
        mock_call.return_value = {
            "text": '{"description": "A table of orders."}',
            "model": "claude-opus-5-6",
            "prompt_tokens": 100,
            "completion_tokens": 20,
        }
        result = generate_structured(project=self.project, task_name="narrate_table", prompt="describe this table")
        self.assertEqual(result, {"description": "A table of orders."})

        log = LLMCallLog.objects.get()
        self.assertEqual(log.status, LLMCallLog.Status.SUCCESS)
        self.assertEqual(log.task_name, "narrate_table")
        self.assertEqual(log.prompt_tokens, 100)
        self.assertEqual(log.completion_tokens, 20)
        self.assertIsNotNone(log.duration_ms)

    @patch("apps.llm.client._call_claude")
    def test_fenced_json_response_parses_without_error(self, mock_call):
        LLMProviderConfig.objects.create(
            project=self.project, provider=LLMProviderConfig.Provider.CLAUDE, api_key_encrypted="sk-fake"
        )
        mock_call.return_value = {
            "text": '```json\n{"description": "A table of orders."}\n```',
            "model": "claude-opus-5-6",
            "prompt_tokens": 100,
            "completion_tokens": 20,
        }
        result = generate_structured(project=self.project, task_name="narrate_table", prompt="describe this table")
        self.assertEqual(result, {"description": "A table of orders."})

        log = LLMCallLog.objects.get()
        self.assertEqual(log.status, LLMCallLog.Status.SUCCESS)

    @patch("apps.llm.client._call_claude")
    def test_provider_failure_logs_and_raises(self, mock_call):
        LLMProviderConfig.objects.create(
            project=self.project, provider=LLMProviderConfig.Provider.CLAUDE, api_key_encrypted="sk-fake"
        )
        mock_call.side_effect = RuntimeError("connection refused")

        with self.assertRaises(LLMError):
            generate_structured(project=self.project, task_name="narrate_table", prompt="describe this table")

        log = LLMCallLog.objects.get()
        self.assertEqual(log.status, LLMCallLog.Status.FAILURE)
        self.assertIn("connection refused", log.error_message)

    @patch("apps.llm.client._call_claude")
    def test_invalid_json_response_logs_and_raises(self, mock_call):
        LLMProviderConfig.objects.create(
            project=self.project, provider=LLMProviderConfig.Provider.CLAUDE, api_key_encrypted="sk-fake"
        )
        mock_call.return_value = {
            "text": "not json at all",
            "model": "claude-opus-5-6",
            "prompt_tokens": 10,
            "completion_tokens": 5,
        }
        with self.assertRaises(LLMError):
            generate_structured(project=self.project, task_name="narrate_table", prompt="x")

        log = LLMCallLog.objects.get()
        self.assertEqual(log.status, LLMCallLog.Status.FAILURE)
        self.assertIn("not valid JSON", log.error_message)

    def test_no_active_provider_raises_without_calling_anything(self):
        with self.assertRaises(LLMError):
            generate_structured(project=self.project, task_name="narrate_table", prompt="x")
        self.assertEqual(LLMCallLog.objects.count(), 0)

    @patch("apps.llm.client._call_claude")
    @patch("apps.llm.client._call_chatgpt")
    def test_prefers_claude_when_both_active(self, mock_chatgpt, mock_claude):
        LLMProviderConfig.objects.create(
            project=self.project, provider=LLMProviderConfig.Provider.CLAUDE, api_key_encrypted="sk-fake"
        )
        LLMProviderConfig.objects.create(
            project=self.project, provider=LLMProviderConfig.Provider.CHATGPT, api_key_encrypted="sk-fake"
        )
        mock_claude.return_value = {
            "text": "{}",
            "model": "claude-opus-5-6",
            "prompt_tokens": 1,
            "completion_tokens": 1,
        }
        generate_structured(project=self.project, task_name="t", prompt="x")
        mock_claude.assert_called_once()
        mock_chatgpt.assert_not_called()

    @patch("apps.llm.client._call_azure_openai")
    def test_azure_openai_is_dispatched_when_configured(self, mock_call):
        LLMProviderConfig.objects.create(
            project=self.project,
            provider=LLMProviderConfig.Provider.AZURE_OPENAI,
            api_key_encrypted="sk-fake",
            azure_endpoint="https://acme.openai.azure.com/",
            azure_deployment="gpt-4o-deployment",
            azure_api_version="2024-10-21",
        )
        mock_call.return_value = {
            "text": "{}",
            "model": "gpt-4o-deployment",
            "prompt_tokens": 1,
            "completion_tokens": 1,
        }
        generate_structured(project=self.project, task_name="t", prompt="x")
        mock_call.assert_called_once()

        log = LLMCallLog.objects.get()
        self.assertEqual(log.provider, LLMProviderConfig.Provider.AZURE_OPENAI)


def _fake_config(model):
    return MagicMock(api_key_encrypted="sk-fake", resolved_model=MagicMock(return_value=model))


def _bad_request_error(param, message="Unsupported value"):
    request = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
    response = httpx.Response(400, request=request, json={"error": {"message": message, "param": param, "code": "unsupported_value"}})
    return openai.BadRequestError(message, response=response, body={"message": message, "param": param, "code": "unsupported_value"})


def _fake_completion(model="gpt-4o"):
    return MagicMock(
        choices=[MagicMock(message=MagicMock(content='{"description": "x"}'))],
        usage=MagicMock(prompt_tokens=10, completion_tokens=5),
    )


class ClaudeRequestTests(SimpleTestCase):
    """Current Claude models reject `temperature` outright (400 "temperature is
    deprecated for this model") and spend part of `max_tokens` on thinking —
    found live when claude-sonnet-4-5 was retired and the default moved on."""

    @patch("anthropic.Anthropic")
    def test_call_sends_no_temperature_and_leaves_room_for_thinking(self, mock_cls):
        client = mock_cls.return_value
        client.messages.create.return_value = MagicMock(
            content=[MagicMock(type="thinking"), MagicMock(type="text", text="ok")],
            usage=MagicMock(input_tokens=3, output_tokens=1),
        )
        result = _call_claude(_fake_config("claude-opus-5-6"), "prompt", 0.2)
        kwargs = client.messages.create.call_args.kwargs
        self.assertNotIn("temperature", kwargs)
        self.assertGreaterEqual(kwargs["max_tokens"], 16000)
        self.assertEqual(result["text"], "ok")

    @patch("anthropic.Anthropic")
    def test_stream_sends_no_temperature(self, mock_cls):
        stream = mock_cls.return_value.messages.stream.return_value.__enter__.return_value
        stream.text_stream = iter(["o", "k"])
        stream.get_final_message.return_value = MagicMock(usage=MagicMock(input_tokens=3, output_tokens=1))
        self.assertEqual("".join(_stream_claude(_fake_config("claude-opus-5-6"), "prompt", 0.2)), "ok")
        self.assertNotIn("temperature", mock_cls.return_value.messages.stream.call_args.kwargs)

    def test_default_claude_model_is_a_current_one(self):
        config = LLMProviderConfig(provider=LLMProviderConfig.Provider.CLAUDE)
        self.assertEqual(config.resolved_model(), "claude-opus-5-6")


class ChatGptTemperatureTests(SimpleTestCase):
    """Regression test for a live error: newer OpenAI "reasoning" models
    (o1/o3/o4-*, and gpt-5 confirmed live) reject any temperature value other
    than the default (1) — 'Unsupported value: temperature does not support
    0.2 with this model.' Two layers: a known-prefix list skips sending it
    proactively, and a fallback retry-without-temperature catches any model
    the list doesn't yet know about (OpenAI ships these faster than a
    hardcoded list can track)."""

    @patch("openai.OpenAI")
    def test_ordinary_model_still_sends_temperature(self, mock_openai_cls):
        mock_client = MagicMock()
        mock_client.chat.completions.create.return_value = _fake_completion()
        mock_openai_cls.return_value = mock_client

        _call_chatgpt(_fake_config("gpt-4o"), "prompt", 0.2)

        kwargs = mock_client.chat.completions.create.call_args.kwargs
        self.assertEqual(kwargs["temperature"], 0.2)

    @patch("openai.OpenAI")
    def test_known_reasoning_model_prefixes_skip_temperature_proactively(self, mock_openai_cls):
        mock_client = MagicMock()
        mock_client.chat.completions.create.return_value = _fake_completion()
        mock_openai_cls.return_value = mock_client

        for model in ("gpt-5", "gpt-5-mini", "o1", "o1-mini", "o3-mini", "o4-mini"):
            with self.subTest(model=model):
                mock_client.chat.completions.create.reset_mock()
                _call_chatgpt(_fake_config(model), "prompt", 0.2)
                kwargs = mock_client.chat.completions.create.call_args.kwargs
                self.assertNotIn("temperature", kwargs)

    @patch("openai.OpenAI")
    def test_unknown_model_retries_without_temperature_on_the_specific_error(self, mock_openai_cls):
        mock_client = MagicMock()
        mock_client.chat.completions.create.side_effect = [_bad_request_error("temperature"), _fake_completion()]
        mock_openai_cls.return_value = mock_client

        result = _call_chatgpt(_fake_config("gpt-6-hypothetical"), "prompt", 0.2)

        self.assertEqual(mock_client.chat.completions.create.call_count, 2)
        first_kwargs = mock_client.chat.completions.create.call_args_list[0].kwargs
        second_kwargs = mock_client.chat.completions.create.call_args_list[1].kwargs
        self.assertEqual(first_kwargs["temperature"], 0.2)
        self.assertNotIn("temperature", second_kwargs)
        self.assertEqual(result["text"], '{"description": "x"}')

    @patch("openai.OpenAI")
    def test_bad_request_for_an_unrelated_param_is_not_swallowed(self, mock_openai_cls):
        mock_client = MagicMock()
        mock_client.chat.completions.create.side_effect = _bad_request_error("response_format")
        mock_openai_cls.return_value = mock_client

        with self.assertRaises(openai.BadRequestError):
            _call_chatgpt(_fake_config("gpt-4o"), "prompt", 0.2)
        self.assertEqual(mock_client.chat.completions.create.call_count, 1)


class OpenAiCompatibleJsonWordTests(SimpleTestCase):
    """Regression test for a live error: response_format={"type":
    "json_object"} makes OpenAI reject the request outright (400
    invalid_request_error) unless the literal word "json" appears somewhere
    in the messages. Every caller so far happened to mention "JSON"
    explicitly in its own prompt — Get Answer's Prompt Builder was the first
    to build a prompt with no such guarantee, so this is enforced once, here,
    for every current and future OpenAI-compatible caller."""

    @patch("openai.OpenAI")
    def test_prompt_without_json_gets_a_json_instruction_appended(self, mock_openai_cls):
        mock_client = MagicMock()
        mock_client.chat.completions.create.return_value = _fake_completion()
        mock_openai_cls.return_value = mock_client

        _call_chatgpt(_fake_config("gpt-4o"), "What was the revenue last quarter?", 0.2)

        sent_content = mock_client.chat.completions.create.call_args.kwargs["messages"][0]["content"]
        self.assertIn("json", sent_content.lower())
        self.assertTrue(sent_content.startswith("What was the revenue last quarter?"))

    @patch("openai.OpenAI")
    def test_prompt_already_mentioning_json_is_left_untouched(self, mock_openai_cls):
        mock_client = MagicMock()
        mock_client.chat.completions.create.return_value = _fake_completion()
        mock_openai_cls.return_value = mock_client

        _call_chatgpt(_fake_config("gpt-4o"), "Respond with ONLY a JSON object.", 0.2)

        sent_content = mock_client.chat.completions.create.call_args.kwargs["messages"][0]["content"]
        self.assertEqual(sent_content, "Respond with ONLY a JSON object.")


def _fake_stream_chunk(content=None, usage=None):
    """One OpenAI streaming chunk. A content chunk has a choices[0].delta.content
    and no usage; the final usage-only chunk has empty choices and a usage."""
    if usage is not None:
        return MagicMock(choices=[], usage=usage)
    return MagicMock(choices=[MagicMock(delta=MagicMock(content=content))], usage=None)


def _stream_provider(deltas, model="claude-x", prompt_tokens=7, completion_tokens=11):
    """A stand-in for a low-level `_stream_*` generator: yields each delta, then
    returns the same metadata dict the real ones do (captured via yield from)."""

    def gen(config, prompt, temperature):
        for delta in deltas:
            yield delta
        return {
            "text": "".join(deltas),
            "model": model,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
        }

    return gen


class GenerateTextStreamTests(TestCase):
    """The plain-text streaming counterpart of generate_structured.
    Yields text deltas as they arrive, then logs exactly one LLMCallLog row."""

    def setUp(self):
        _, self.owner, self.project = make_project("stream")

    @patch("apps.llm.client._stream_claude")
    def test_yields_deltas_then_logs_success_with_assembled_text(self, mock_stream):
        LLMProviderConfig.objects.create(
            project=self.project, provider=LLMProviderConfig.Provider.CLAUDE, api_key_encrypted="sk-fake"
        )
        mock_stream.side_effect = _stream_provider(["Rev", "enue ", "grew."])

        gen = generate_text_stream(project=self.project, task_name="final_reply", prompt="summarize")
        deltas = list(gen)

        self.assertEqual(deltas, ["Rev", "enue ", "grew."])
        log = LLMCallLog.objects.get()
        self.assertEqual(log.status, LLMCallLog.Status.SUCCESS)
        self.assertEqual(log.response, "Revenue grew.")
        self.assertEqual(log.prompt_tokens, 7)
        self.assertEqual(log.completion_tokens, 11)
        self.assertIsNotNone(log.duration_ms)

    @patch("apps.llm.client._stream_claude")
    def test_returns_the_full_text_as_the_generators_return_value(self, mock_stream):
        LLMProviderConfig.objects.create(
            project=self.project, provider=LLMProviderConfig.Provider.CLAUDE, api_key_encrypted="sk-fake"
        )
        mock_stream.side_effect = _stream_provider(["a", "b", "c"])

        gen = generate_text_stream(project=self.project, task_name="t", prompt="x")
        # Drive the generator to exhaustion to capture its StopIteration value.
        full = None
        try:
            while True:
                next(gen)
        except StopIteration as stop:
            full = stop.value
        self.assertEqual(full, "abc")

    @patch("apps.llm.client._stream_claude")
    def test_mid_stream_failure_logs_failure_and_raises(self, mock_stream):
        LLMProviderConfig.objects.create(
            project=self.project, provider=LLMProviderConfig.Provider.CLAUDE, api_key_encrypted="sk-fake"
        )

        def boom(config, prompt, temperature):
            yield "partial"
            raise RuntimeError("stream dropped")
            yield  # pragma: no cover

        mock_stream.side_effect = boom

        with self.assertRaises(LLMError):
            list(generate_text_stream(project=self.project, task_name="t", prompt="x"))

        log = LLMCallLog.objects.get()
        self.assertEqual(log.status, LLMCallLog.Status.FAILURE)
        self.assertIn("stream dropped", log.error_message)

    def test_no_active_provider_raises_without_logging(self):
        with self.assertRaises(LLMError):
            list(generate_text_stream(project=self.project, task_name="t", prompt="x"))
        self.assertEqual(LLMCallLog.objects.count(), 0)


class StreamOpenAiCompatibleTests(SimpleTestCase):
    """The OpenAI/Azure streaming loop itself — plain text (no JSON response
    format), content chunks accumulated, the final usage-only chunk read for
    token counts."""

    def test_accumulates_content_chunks_and_reads_final_usage(self):
        client = MagicMock()
        client.chat.completions.create.return_value = iter([
            _fake_stream_chunk(content="Hel"),
            _fake_stream_chunk(content="lo"),
            _fake_stream_chunk(content=None),  # a keep-alive/empty delta, skipped
            _fake_stream_chunk(usage=MagicMock(prompt_tokens=3, completion_tokens=4)),
        ])

        gen = _stream_openai_compatible(client, "gpt-4o", "hi", 0.2)
        deltas = []
        try:
            while True:
                deltas.append(next(gen))
        except StopIteration as stop:
            meta = stop.value

        self.assertEqual(deltas, ["Hel", "lo"])
        self.assertEqual(meta["text"], "Hello")
        self.assertEqual(meta["prompt_tokens"], 3)
        self.assertEqual(meta["completion_tokens"], 4)
        # Plain text streaming — never the JSON response_format the structured
        # path forces (streaming JSON to a chat bubble would be meaningless).
        kwargs = client.chat.completions.create.call_args.kwargs
        self.assertNotIn("response_format", kwargs)
        self.assertTrue(kwargs["stream"])

    def test_reasoning_model_skips_temperature(self):
        client = MagicMock()
        client.chat.completions.create.return_value = iter([
            _fake_stream_chunk(usage=MagicMock(prompt_tokens=1, completion_tokens=1)),
        ])
        list(_stream_openai_compatible(client, "gpt-5", "hi", 0.2))
        self.assertNotIn("temperature", client.chat.completions.create.call_args.kwargs)


class LLMProviderConfigModelTests(TestCase):
    def setUp(self):
        _, self.owner, self.project = make_project("resolve")

    def test_resolved_model_uses_azure_deployment_for_azure_openai(self):
        config = LLMProviderConfig.objects.create(
            project=self.project,
            provider=LLMProviderConfig.Provider.AZURE_OPENAI,
            api_key_encrypted="sk-fake",
            azure_deployment="gpt-4o-deployment",
            default_model="this-is-ignored-for-azure",
        )
        self.assertEqual(config.resolved_model(), "gpt-4o-deployment")


class AzureOpenAiTests(SimpleTestCase):
    """_call_azure_openai shares _call_openai_compatible with _call_chatgpt
    (same reasoning-model temperature handling, see ChatGptTemperatureTests
    above) — only the client construction (endpoint/deployment/api_version)
    differs, which is what these tests actually exercise."""

    @patch("openai.AzureOpenAI")
    def test_ordinary_model_still_sends_temperature(self, mock_azure_cls):
        mock_client = MagicMock()
        mock_client.chat.completions.create.return_value = _fake_completion()
        mock_azure_cls.return_value = mock_client

        _call_azure_openai(_fake_config("gpt-4o-deployment"), "prompt", 0.2)

        kwargs = mock_client.chat.completions.create.call_args.kwargs
        self.assertEqual(kwargs["temperature"], 0.2)

    @patch("openai.AzureOpenAI")
    def test_known_reasoning_model_prefixes_skip_temperature_proactively(self, mock_azure_cls):
        mock_client = MagicMock()
        mock_client.chat.completions.create.return_value = _fake_completion()
        mock_azure_cls.return_value = mock_client

        _call_azure_openai(_fake_config("o1-mini"), "prompt", 0.2)

        kwargs = mock_client.chat.completions.create.call_args.kwargs
        self.assertNotIn("temperature", kwargs)

    @patch("openai.AzureOpenAI")
    def test_client_constructed_with_endpoint_and_api_version(self, mock_azure_cls):
        mock_client = MagicMock()
        mock_client.chat.completions.create.return_value = _fake_completion()
        mock_azure_cls.return_value = mock_client

        config = MagicMock(
            api_key_encrypted="sk-fake",
            azure_endpoint="https://acme.openai.azure.com/",
            azure_api_version="2024-10-21",
            resolved_model=MagicMock(return_value="gpt-4o-deployment"),
        )
        _call_azure_openai(config, "prompt", 0.2)

        mock_azure_cls.assert_called_once_with(
            api_key="sk-fake",
            azure_endpoint="https://acme.openai.azure.com/",
            api_version="2024-10-21",
        )

    @patch("openai.AzureOpenAI")
    def test_result_uses_deployment_name_as_model(self, mock_azure_cls):
        mock_client = MagicMock()
        mock_client.chat.completions.create.return_value = _fake_completion()
        mock_azure_cls.return_value = mock_client

        result = _call_azure_openai(_fake_config("gpt-4o-deployment"), "prompt", 0.2)
        self.assertEqual(result["model"], "gpt-4o-deployment")
        self.assertEqual(result["text"], '{"description": "x"}')


class LLMConfigAPITests(APITestCase):
    def setUp(self):
        self.org, self.owner, self.project = make_project("api")
        self.architect = User.objects.create_user(
            username="architect", email="architect@example.com", password="pw123456789"
        )
        OrganizationMembership.objects.create(
            user=self.architect, organization=self.org, role=OrganizationMembership.Role.MEMBER
        )
        UserProjectRole.objects.create(user=self.architect, project=self.project, role=UserProjectRole.Role.ARCHITECT)

    def auth_as(self, user):
        login = self.client.post("/api/v1/auth/login/", {"username": user.username, "password": "pw123456789"})
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")

    def test_owner_can_create_config_and_key_is_never_exposed(self):
        self.auth_as(self.owner)
        response = self.client.post(
            f"/api/v1/projects/{self.project.id}/llm-configs/",
            {"provider": "claude", "api_key": "sk-ant-supersecret"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(response.data["has_key"])
        self.assertNotIn("api_key_encrypted", response.data)
        self.assertNotIn("sk-ant-supersecret", str(response.data))

        config = LLMProviderConfig.objects.get()
        self.assertEqual(config.api_key_encrypted, "sk-ant-supersecret")  # decrypted transparently on read

    def test_architect_cannot_manage_keys(self):
        self.auth_as(self.architect)
        response = self.client.post(
            f"/api/v1/projects/{self.project.id}/llm-configs/",
            {"provider": "claude", "api_key": "sk-ant-x"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_architect_can_read_configs(self):
        LLMProviderConfig.objects.create(
            project=self.project, provider=LLMProviderConfig.Provider.CLAUDE, api_key_encrypted="sk-fake"
        )
        self.auth_as(self.architect)
        response = self.client.get(f"/api/v1/projects/{self.project.id}/llm-configs/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 1)

    def test_blank_api_key_on_update_keeps_existing_key(self):
        config = LLMProviderConfig.objects.create(
            project=self.project, provider=LLMProviderConfig.Provider.CLAUDE, api_key_encrypted="sk-original"
        )
        self.auth_as(self.owner)
        response = self.client.patch(f"/api/v1/llm-configs/{config.id}/", {"is_active": False}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        config.refresh_from_db()
        self.assertEqual(config.api_key_encrypted, "sk-original")
        self.assertFalse(config.is_active)

    def test_owner_can_create_azure_openai_config_with_extra_fields(self):
        self.auth_as(self.owner)
        response = self.client.post(
            f"/api/v1/projects/{self.project.id}/llm-configs/",
            {
                "provider": "azure_openai",
                "api_key": "azure-secret-key",
                "azure_endpoint": "https://acme.openai.azure.com/",
                "azure_deployment": "gpt-4o-deployment",
                "azure_api_version": "2024-10-21",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["azure_endpoint"], "https://acme.openai.azure.com/")
        self.assertEqual(response.data["azure_deployment"], "gpt-4o-deployment")
        self.assertEqual(response.data["azure_api_version"], "2024-10-21")
        self.assertNotIn("azure-secret-key", str(response.data))

    def test_architect_can_read_logs(self):
        LLMCallLog.objects.create(
            project=self.project,
            task_name="narrate_table",
            provider=LLMProviderConfig.Provider.CLAUDE,
            status=LLMCallLog.Status.SUCCESS,
            prompt="x",
        )
        self.auth_as(self.architect)
        response = self.client.get(f"/api/v1/projects/{self.project.id}/llm-logs/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 1)


class LLMCallLogFilterTests(APITestCase):
    def setUp(self):
        self.org, self.owner, self.project = make_project("filt")
        self.other = User.objects.create_user(username="other", email="other@example.com", password="pw123456789")
        OrganizationMembership.objects.create(user=self.other, organization=self.org, role=OrganizationMembership.Role.MEMBER)
        UserProjectRole.objects.create(user=self.other, project=self.project, role=UserProjectRole.Role.ARCHITECT)

        self.log_a = LLMCallLog.objects.create(
            project=self.project,
            task_name="narrate_table",
            provider=LLMProviderConfig.Provider.CLAUDE,
            status=LLMCallLog.Status.SUCCESS,
            prompt="x",
            triggered_by=self.owner,
        )
        self.log_b = LLMCallLog.objects.create(
            project=self.project,
            task_name="suggest_lineage",
            provider=LLMProviderConfig.Provider.CHATGPT,
            status=LLMCallLog.Status.FAILURE,
            prompt="y",
            triggered_by=self.other,
        )

    def auth_as(self, user):
        login = self.client.post("/api/v1/auth/login/", {"username": user.username, "password": "pw123456789"})
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")

    def test_filter_by_task_name(self):
        self.auth_as(self.owner)
        response = self.client.get(f"/api/v1/projects/{self.project.id}/llm-logs/?task_name=narrate_table")
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["id"], self.log_a.id)

    def test_filter_by_provider(self):
        self.auth_as(self.owner)
        response = self.client.get(f"/api/v1/projects/{self.project.id}/llm-logs/?provider=chatgpt")
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["id"], self.log_b.id)

    def test_filter_by_status(self):
        self.auth_as(self.owner)
        response = self.client.get(f"/api/v1/projects/{self.project.id}/llm-logs/?status=failure")
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["id"], self.log_b.id)

    def test_filter_by_triggered_by(self):
        self.auth_as(self.owner)
        response = self.client.get(f"/api/v1/projects/{self.project.id}/llm-logs/?triggered_by={self.other.id}")
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["id"], self.log_b.id)

    def test_filter_by_date_range_excludes_out_of_range(self):
        self.auth_as(self.owner)
        future = (self.log_a.created_at + timedelta(days=5)).date().isoformat()
        response = self.client.get(f"/api/v1/projects/{self.project.id}/llm-logs/?date_from={future}")
        self.assertEqual(response.data["count"], 0)

    def test_filter_by_date_range_includes_today(self):
        self.auth_as(self.owner)
        today = self.log_a.created_at.date().isoformat()
        response = self.client.get(
            f"/api/v1/projects/{self.project.id}/llm-logs/?date_from={today}&date_to={today}"
        )
        self.assertEqual(response.data["count"], 2)

    def test_combined_filters_are_anded(self):
        self.auth_as(self.owner)
        response = self.client.get(
            f"/api/v1/projects/{self.project.id}/llm-logs/?provider=claude&status=failure"
        )
        self.assertEqual(response.data["count"], 0)

    def test_filter_options_returns_distinct_task_names_and_users(self):
        self.auth_as(self.owner)
        response = self.client.get(f"/api/v1/projects/{self.project.id}/llm-logs/filter-options/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(set(response.data["task_names"]), {"narrate_table", "suggest_lineage"})
        usernames = {row["username"] for row in response.data["triggered_by"]}
        self.assertEqual(usernames, {self.owner.username, self.other.username})

    def test_any_org_member_including_viewer_can_read_logs_and_filter_options(self):
        # The module grid only gates writes here; reads are open to any org member
        # (same as every other read-only viewset in this app) — LLMCallLogViewSet
        # has no write action, so LOG_READ_ROLES doesn't actually narrow GET access.
        viewer = User.objects.create_user(username="viewer2", email="viewer2@example.com", password="pw123456789")
        OrganizationMembership.objects.create(user=viewer, organization=self.org, role=OrganizationMembership.Role.MEMBER)
        UserProjectRole.objects.create(user=viewer, project=self.project, role=UserProjectRole.Role.VIEWER)
        self.auth_as(viewer)
        response = self.client.get(f"/api/v1/projects/{self.project.id}/llm-logs/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        response = self.client.get(f"/api/v1/projects/{self.project.id}/llm-logs/filter-options/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)


class ScopeResolverTests(TestCase):
    def setUp(self):
        self.org, self.owner, self.project = make_project("scope")

    def make_log(self, scope_type, scope_id):
        return LLMCallLog.objects.create(
            project=self.project,
            task_name="t",
            provider=LLMProviderConfig.Provider.CLAUDE,
            status=LLMCallLog.Status.SUCCESS,
            prompt="x",
            scope_type=scope_type,
            scope_id=scope_id,
        )

    def test_no_scope_resolves_to_none(self):
        log = self.make_log("", None)
        self.assertEqual(resolve_scope(log), (None, None))

    def test_stale_scope_id_resolves_to_none_not_error(self):
        log = self.make_log(LLMCallLog.ScopeType.KPI, 999999)
        self.assertEqual(resolve_scope(log), (None, None))

    def test_project_scope(self):
        log = self.make_log(LLMCallLog.ScopeType.PROJECT, self.project.id)
        name, url = resolve_scope(log)
        self.assertEqual(name, self.project.name)
        self.assertEqual(url, f"/orgs/{self.org.slug}/projects/{self.project.id}")

    def test_table_scope(self):
        from apps.catalog.models import DsTable
        from apps.datasources.models import DataSource, DBType

        datasource = DataSource.objects.create(
            project=self.project,
            db_type=DBType.objects.get(code="postgresql"),
            name="ds",
            host="x",
            port=5432,
            database_name="x",
            username="x",
            password_encrypted="x",
            created_by=self.owner,
        )
        table = DsTable.objects.create(datasource=datasource, schema_name="public", table_name="orders")
        log = self.make_log(LLMCallLog.ScopeType.TABLE, table.id)
        name, url = resolve_scope(log)
        self.assertEqual(name, "public.orders")
        self.assertIn(f"openTable={table.id}", url)

    def test_kpi_scope(self):
        from apps.kpis.models import KpiDomain, ProjectKpi

        kpi = ProjectKpi.objects.create(
            project=self.project, domain=KpiDomain.objects.get(code="finance"), name="Gross Margin", created_by=self.owner
        )
        log = self.make_log(LLMCallLog.ScopeType.KPI, kpi.id)
        name, url = resolve_scope(log)
        self.assertEqual(name, "Gross Margin")
        self.assertIn(f"openKpi={kpi.id}", url)

    def test_workflow_node_scope_points_at_the_workflow(self):
        # scope_id is the workflow's id, not a node id — the node the "chat
        # with AI" call was about may only exist in the canvas's local state
        # (not yet saved), so there's nothing more specific to resolve.
        from apps.agents_studio.models import WorkflowDefinition

        workflow = WorkflowDefinition.objects.create(project=self.project, name="Nightly check")
        log = self.make_log(LLMCallLog.ScopeType.WORKFLOW_NODE, workflow.id)
        name, url = resolve_scope(log)
        self.assertEqual(name, "Nightly check")
        self.assertEqual(url, f"/orgs/{self.org.slug}/projects/{self.project.id}/agents-studio/{workflow.id}")


class AzureEndpointValidationTests(SimpleTestCase):
    """The worker sends the stored API key to `azure_endpoint`
    (docs/SECURITY_REVIEW.md, SSRF through the LLM provider URL)."""

    def _validate(self, value):
        from rest_framework import serializers as drf_serializers

        from .serializers import LLMProviderConfigSerializer

        try:
            return LLMProviderConfigSerializer().validate_azure_endpoint(value), None
        except drf_serializers.ValidationError as exc:
            return None, exc

    def test_azure_hosts_are_accepted(self):
        for url in ("https://acme.openai.azure.com/", "https://acme.cognitiveservices.azure.com", ""):
            with self.subTest(url):
                self.assertIsNone(self._validate(url)[1])

    def test_internal_plain_http_and_foreign_hosts_are_refused(self):
        for url in (
            "http://acme.openai.azure.com/",
            "https://169.254.169.254/",
            "http://redis:6379/",
            "https://evil.example/",
            "https://openai.azure.com.evil.example/",
            "https://user:pw@acme.openai.azure.com/",
            "file:///etc/passwd",
        ):
            with self.subTest(url):
                self.assertIsNotNone(self._validate(url)[1])
