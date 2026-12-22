"""Common entrypoint every AI agent (Schema Narrator, and future agents) calls
through. Resolves the project's configured provider, makes the call, and
unconditionally logs it to LLMCallLog — success or failure — so AI usage across
the whole platform can be analyzed from one table later (cost, latency,
reliability, which scope/task is calling it)."""

import json
import re
import time

from .models import LLMCallLog, LLMProviderConfig


class LLMError(Exception):
    pass


# Providers are told to return a bare JSON object but wrap it in a markdown
# code fence often enough that this has to be handled unconditionally. The
# opening fence's language tag (json, JSON, or none) is matched narrowly — only
# identifier characters — so it can't swallow JSON content that happens to
# start on the same line (e.g. "```json{...}"). The closing fence is only
# stripped when present at the very end, since a response can legitimately end
# either way (closed cleanly, or cut off after the JSON body) — never searched
# for mid-string, which could truncate real JSON content that happens to
# contain "```" inside a string value.
_OPENING_FENCE_RE = re.compile(r"^```[a-zA-Z0-9_+-]*\n?")


def _strip_code_fence(text):
    text = text.strip()
    if not text.startswith("```"):
        return text
    text = _OPENING_FENCE_RE.sub("", text, count=1)
    if text.endswith("```"):
        text = text[: -len("```")]
    return text.strip()


def _resolve_config(project, provider):
    configs = LLMProviderConfig.objects.filter(project=project, is_active=True)
    if provider:
        config = configs.filter(provider=provider).first()
        if not config:
            raise LLMError(f"No active {provider} configuration for this project.")
        return config

    active = list(configs)
    if not active:
        raise LLMError("No active LLM provider configured for this project.")
    if len(active) == 1:
        return active[0]
    # Both configured and active — prefer Claude deterministically.
    return next((c for c in active if c.provider == LLMProviderConfig.Provider.CLAUDE), active[0])


# --- Vision -------------------------------------------------------------------
#
# An image is passed as {"media_type": "image/png", "data": "<base64>"}. Both
# provider families accept images in the same place (the user message's content
# becomes a list of blocks instead of a string) but spell the block differently,
# so each _call_* builds its own. Callers never see either shape.

MAX_IMAGES_PER_CALL = 5
SUPPORTED_IMAGE_MEDIA_TYPES = ("image/png", "image/jpeg", "image/webp", "image/gif")


def _validate_images(images):
    if not images:
        return []
    if len(images) > MAX_IMAGES_PER_CALL:
        raise LLMError(f"At most {MAX_IMAGES_PER_CALL} images can be sent in one call.")
    for image in images:
        if image.get("media_type") not in SUPPORTED_IMAGE_MEDIA_TYPES:
            raise LLMError(
                f"Unsupported image type {image.get('media_type')!r}. "
                f"Supported: {', '.join(SUPPORTED_IMAGE_MEDIA_TYPES)}."
            )
        if not image.get("data"):
            raise LLMError("An image was passed with no data.")
    return images


def _claude_content(prompt, images):
    if not images:
        return prompt
    blocks = [
        {"type": "image", "source": {"type": "base64", "media_type": i["media_type"], "data": i["data"]}}
        for i in images
    ]
    blocks.append({"type": "text", "text": prompt})
    return blocks


def _openai_content(prompt, images):
    if not images:
        return prompt
    blocks = [
        {"type": "image_url", "image_url": {"url": f"data:{i['media_type']};base64,{i['data']}"}} for i in images
    ]
    blocks.append({"type": "text", "text": prompt})
    return blocks


# Thinking tokens count against `max_tokens` on current Claude models, so the
# cap leaves room for both the reasoning and the answer. Kept under the size at
# which the SDK insists on streaming a non-streamed request.
CLAUDE_MAX_TOKENS = 16000


def _call_claude(config, prompt, temperature, images=None):
    import anthropic

    client = anthropic.Anthropic(api_key=config.api_key_encrypted)
    model = config.resolved_model()
    # No `temperature`: current Claude models reject it (thinking is adaptive
    # and always on), so `temperature` only steers the OpenAI-family calls.
    response = client.messages.create(
        model=model,
        max_tokens=CLAUDE_MAX_TOKENS,
        messages=[{"role": "user", "content": _claude_content(prompt, images)}],
    )
    text = "".join(block.text for block in response.content if block.type == "text")
    return {
        "text": text,
        "model": model,
        "prompt_tokens": response.usage.input_tokens,
        "completion_tokens": response.usage.output_tokens,
    }


# OpenAI's newer "reasoning" models (o1/o3/o4-*, and now the gpt-5 family per a
# live error hit against gpt-5) only support the default temperature (1) and
# reject any other value outright ("Unsupported value: 'temperature' does not
# support 0.2 with this model"). Prefix-matched so every sub-variant (o1-mini,
# gpt-5-nano, ...) is covered without listing each one — proactively skips
# sending the parameter for models we already know reject it, so most calls
# never need the fallback retry below.
_NO_CUSTOM_TEMPERATURE_PREFIXES = ("o1", "o3", "o4", "gpt-5")


def _supports_custom_temperature(model):
    return not model.lower().startswith(_NO_CUSTOM_TEMPERATURE_PREFIXES)


def _ensure_json_mentioned(prompt):
    """response_format={"type": "json_object"} makes OpenAI reject the request
    outright (400 invalid_request_error) unless the literal word "json"
    appears somewhere in the messages. Every caller so far has happened to
    mention "JSON" explicitly in its prompt (e.g. config_suggester's "Respond
    with ONLY a JSON object..."), which is why this was never hit until a
    caller (Get Answer's Prompt Builder) allowed a prompt assembled entirely
    from steps with no such guarantee."""
    if "json" in prompt.lower():
        return prompt
    return prompt + "\n\nRespond with a valid JSON object."


def _call_openai_compatible(client, model, prompt, temperature, images=None):
    """Shared by _call_chatgpt and _call_azure_openai — both are the same
    openai SDK chat-completions interface (openai.OpenAI vs. openai.AzureOpenAI
    differ only in how the client itself is constructed), so only the client
    construction lives in each provider's own function."""
    import openai

    kwargs = {
        "model": model,
        "response_format": {"type": "json_object"},
        "messages": [{"role": "user", "content": _openai_content(_ensure_json_mentioned(prompt), images)}],
    }
    if _supports_custom_temperature(model):
        kwargs["temperature"] = temperature

    try:
        response = client.chat.completions.create(**kwargs)
    except openai.BadRequestError as exc:
        # Catches any model the prefix list above doesn't yet know about
        # (OpenAI ships new reasoning-tier models faster than this list can
        # be kept current) — retry once without temperature rather than
        # failing a call that would otherwise succeed with the default.
        if exc.param == "temperature" and "temperature" in kwargs:
            kwargs.pop("temperature")
            response = client.chat.completions.create(**kwargs)
        else:
            raise

    return {
        "text": response.choices[0].message.content,
        "model": model,
        "prompt_tokens": response.usage.prompt_tokens,
        "completion_tokens": response.usage.completion_tokens,
    }


def _call_chatgpt(config, prompt, temperature, images=None):
    import openai

    client = openai.OpenAI(api_key=config.api_key_encrypted)
    return _call_openai_compatible(client, config.resolved_model(), prompt, temperature, images)


def _call_azure_openai(config, prompt, temperature, images=None):
    import openai

    client = openai.AzureOpenAI(
        api_key=config.api_key_encrypted,
        azure_endpoint=config.azure_endpoint,
        api_version=config.azure_api_version,
    )
    # The "model" Azure's SDK expects is actually the deployment name — Azure
    # calls a deployment, not a model directly (AZURE_OPENAI.md §2).
    return _call_openai_compatible(client, config.resolved_model(), prompt, temperature, images)


def _dispatch(config, prompt, temperature, images=None):
    # Resolved by name at call time (not a module-load-time dict of direct
    # function references) so tests can @patch("apps.llm.client._call_claude")
    # and actually intercept the call.
    if config.provider == LLMProviderConfig.Provider.CLAUDE:
        return _call_claude(config, prompt, temperature, images)
    if config.provider == LLMProviderConfig.Provider.AZURE_OPENAI:
        return _call_azure_openai(config, prompt, temperature, images)
    return _call_chatgpt(config, prompt, temperature, images)


# --- Streaming -----------------------------------------------------------------
#
# The streaming counterpart of the structured path above. Two deliberate
# differences from `generate_structured`:
#   1. It yields **plain text** deltas as they arrive, never JSON — it
#      streams the final *human-readable* reply token by token, not a
#      structured answer (streaming half-built JSON to a chat bubble would be
#      meaningless). So no `response_format={"type": "json_object"}`, no
#      `json.loads`.
#   2. Each low-level `_stream_*` is a generator that `yield`s text deltas and
#      `return`s the same `{text, model, prompt_tokens, completion_tokens}`
#      metadata dict the non-streaming `_call_*` functions return — captured via
#      `yield from`'s own return-value passing, so `generate_text_stream` can log
#      exactly one `LLMCallLog` row at the end, same as the structured path.


def _stream_claude(config, prompt, temperature):
    import anthropic

    client = anthropic.Anthropic(api_key=config.api_key_encrypted)
    model = config.resolved_model()
    parts = []
    with client.messages.stream(
        model=model,
        max_tokens=CLAUDE_MAX_TOKENS,
        messages=[{"role": "user", "content": prompt}],
    ) as stream:
        for delta in stream.text_stream:
            parts.append(delta)
            yield delta
        final = stream.get_final_message()
    return {
        "text": "".join(parts),
        "model": model,
        "prompt_tokens": final.usage.input_tokens,
        "completion_tokens": final.usage.output_tokens,
    }


def _stream_openai_compatible(client, model, prompt, temperature):
    """Shared by _stream_chatgpt and _stream_azure_openai, mirroring
    _call_openai_compatible — same chat-completions interface, only the client
    construction differs. `stream_options={"include_usage": True}` asks the API
    for a final usage-only chunk so the LLMCallLog row keeps its token counts;
    a provider that ignores the option simply logs zeros rather than failing."""
    kwargs = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    if _supports_custom_temperature(model):
        kwargs["temperature"] = temperature

    parts = []
    usage = None
    for chunk in client.chat.completions.create(**kwargs):
        # The usage-only final chunk carries no choices; a content chunk carries
        # no usage — handle each independently rather than assuming both.
        if chunk.choices:
            delta = chunk.choices[0].delta.content
            if delta:
                parts.append(delta)
                yield delta
        if getattr(chunk, "usage", None):
            usage = chunk.usage
    return {
        "text": "".join(parts),
        "model": model,
        "prompt_tokens": usage.prompt_tokens if usage else 0,
        "completion_tokens": usage.completion_tokens if usage else 0,
    }


def _stream_chatgpt(config, prompt, temperature):
    import openai

    client = openai.OpenAI(api_key=config.api_key_encrypted)
    return (yield from _stream_openai_compatible(client, config.resolved_model(), prompt, temperature))


def _stream_azure_openai(config, prompt, temperature):
    import openai

    client = openai.AzureOpenAI(
        api_key=config.api_key_encrypted,
        azure_endpoint=config.azure_endpoint,
        api_version=config.azure_api_version,
    )
    return (yield from _stream_openai_compatible(client, config.resolved_model(), prompt, temperature))


def _dispatch_stream(config, prompt, temperature):
    # Same by-name resolution as _dispatch, so tests can patch a `_stream_*`
    # and actually intercept the call.
    if config.provider == LLMProviderConfig.Provider.CLAUDE:
        return (yield from _stream_claude(config, prompt, temperature))
    if config.provider == LLMProviderConfig.Provider.AZURE_OPENAI:
        return (yield from _stream_azure_openai(config, prompt, temperature))
    return (yield from _stream_chatgpt(config, prompt, temperature))


def generate_text_stream(
    *,
    project,
    task_name,
    prompt,
    provider=None,
    temperature=0.2,
    scope_type="",
    scope_id=None,
    triggered_by=None,
    workflow_run_id=None,
):
    """Streaming, plain-text counterpart of `generate_structured`. A generator:
    yields each text delta as it arrives, then — once the stream is exhausted —
    writes exactly one `LLMCallLog` row (success or failure) just like the
    structured path. Raises `LLMError` on any provider failure (after logging
    it). The caller consumes the deltas (e.g. to emit `token` events over the
    realtime channel) and, if it needs the assembled reply, joins them itself —
    the full text is also on the logged row's `response`."""
    config = _resolve_config(project, provider)
    started = time.monotonic()
    log_kwargs = {
        "project": project,
        "task_name": task_name,
        "provider": config.provider,
        "scope_type": scope_type,
        "scope_id": scope_id,
        "prompt": prompt,
        "triggered_by": triggered_by,
        "workflow_run_id": workflow_run_id,
    }

    try:
        result = yield from _dispatch_stream(config, prompt, temperature)
    except Exception as exc:
        duration_ms = int((time.monotonic() - started) * 1000)
        LLMCallLog.objects.create(
            **log_kwargs,
            status=LLMCallLog.Status.FAILURE,
            error_message=str(exc),
            duration_ms=duration_ms,
        )
        raise LLMError(f"{config.get_provider_display()} streaming call failed: {exc}") from exc

    duration_ms = int((time.monotonic() - started) * 1000)
    LLMCallLog.objects.create(
        **log_kwargs,
        model=result["model"],
        response=result["text"],
        status=LLMCallLog.Status.SUCCESS,
        prompt_tokens=result["prompt_tokens"],
        completion_tokens=result["completion_tokens"],
        duration_ms=duration_ms,
    )
    return result["text"]


def generate_structured(
    *,
    project,
    task_name,
    prompt,
    provider=None,
    temperature=0.2,
    scope_type="",
    scope_id=None,
    triggered_by=None,
    workflow_run_id=None,
    images=None,
):
    """Calls the project's configured LLM provider, requesting a JSON object back.
    Always writes one LLMCallLog row, success or failure. Raises LLMError on any
    failure (after logging it) — callers never need their own try/except around
    the logging concern, only around what to do when generation didn't work.

    `images` is an optional list of {"media_type", "data" (base64)} dicts, sent
    alongside the prompt for providers with vision (DATASOURCE_KNOWLEDGE.md).
    A model without vision fails at the provider call and is logged like any
    other failure."""
    config = _resolve_config(project, provider)
    images = _validate_images(images)
    started = time.monotonic()
    log_kwargs = {
        "project": project,
        "task_name": task_name,
        "provider": config.provider,
        "scope_type": scope_type,
        "scope_id": scope_id,
        # The base64 payload is deliberately kept out of the log: one screenshot
        # would be megabytes of text in a table meant for reading prompts.
        "prompt": prompt if not images else f"[{len(images)} image(s) attached]\n{prompt}",
        "triggered_by": triggered_by,
        "workflow_run_id": workflow_run_id,
    }

    try:
        result = _dispatch(config, prompt, temperature, images)
    except Exception as exc:
        duration_ms = int((time.monotonic() - started) * 1000)
        LLMCallLog.objects.create(
            **log_kwargs,
            status=LLMCallLog.Status.FAILURE,
            error_message=str(exc),
            duration_ms=duration_ms,
        )
        raise LLMError(f"{config.get_provider_display()} call failed: {exc}") from exc

    duration_ms = int((time.monotonic() - started) * 1000)

    try:
        parsed = json.loads(_strip_code_fence(result["text"]))
    except json.JSONDecodeError as exc:
        LLMCallLog.objects.create(
            **log_kwargs,
            model=result["model"],
            response=result["text"],
            status=LLMCallLog.Status.FAILURE,
            error_message=f"Response was not valid JSON: {exc}",
            prompt_tokens=result["prompt_tokens"],
            completion_tokens=result["completion_tokens"],
            duration_ms=duration_ms,
        )
        raise LLMError(f"{config.get_provider_display()} did not return valid JSON: {exc}") from exc

    LLMCallLog.objects.create(
        **log_kwargs,
        model=result["model"],
        response=result["text"],
        status=LLMCallLog.Status.SUCCESS,
        prompt_tokens=result["prompt_tokens"],
        completion_tokens=result["completion_tokens"],
        duration_ms=duration_ms,
    )
    return parsed
