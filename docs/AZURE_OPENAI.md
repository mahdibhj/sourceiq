# LLM providers — Claude, OpenAI and Azure OpenAI

SourceIQ's AI features (Schema Narrator, Relationship Interpreter, Document Analyst, KPI Extractor, Lineage
Mapper, SQL Dev Agent, Agents Studio/Workspace) all call an LLM through one client in `apps/llm`. A project
configures one or more of three providers:

| `provider` | Label | SDK | Needs |
|---|---|---|---|
| `claude` | Claude (Anthropic) | `anthropic` | API key, optional model (default `claude-opus-5-6`) |
| `chatgpt` | ChatGPT (OpenAI) | `openai` (`openai.OpenAI`) | API key, optional model (default `gpt-4o`) |
| `azure_openai` | Azure OpenAI | `openai` (`openai.AzureOpenAI`) | API key, endpoint, deployment name, API version (§2) |

Both SDKs are pinned in `backend/requirements.txt` (`anthropic`, `openai`). No other Python package is needed
for Azure OpenAI: the `openai` SDK ships `AzureOpenAI`.

## 1. How provider configuration works

Everything provider-related lives in `apps/llm`:

- **`LLMProviderConfig`** (`apps/llm/models.py`) — one row per project per provider: `provider`,
  `api_key_encrypted` (`EncryptedTextField`), `default_model`, the three Azure fields (§2), `is_active`.
  `unique_together (project, provider)`. `resolved_model()` returns `azure_deployment` for Azure OpenAI;
  otherwise `default_model`, falling back to `DEFAULT_MODELS[provider]` when blank.
- **`client.py`** — the single entry point every AI feature calls:
  - `generate_structured(project, task_name, prompt, provider=None, temperature=0.2, scope_type, scope_id, triggered_by, workflow_run_id, images=None)` — requests a JSON object back, strips a markdown code fence if the model added one, and parses it.
  - `generate_text_stream(...)` — the streaming, plain-text counterpart (used by Agents Workspace chat replies, `apps/agents_runtime/actions.py`): yields text deltas as they arrive.
  - `_resolve_config()` picks the configuration: the explicitly requested `provider` (error if it has no active config), else the only active one, else Claude when several are active.
  - `_dispatch()` routes to `_call_claude()`, `_call_azure_openai()` or `_call_chatgpt()`; `_dispatch_stream()` does the same for streaming.
- **Every AI agent module is provider-agnostic** — `catalog/narration.py`, `catalog/relationship_interpreter.py`,
  `knowledge/…`, `kpis/kpi_extractor.py`, `kpis/lineage_mapper.py`, `sqldev/agent.py` and the agents apps only
  pass an optional `provider` string through to the client. There is no `claude`/`chatgpt` branching outside
  `apps/llm`.
- **`LLMCallLog.provider`** and `sqldev.QueryExec.llm_provider` reuse `LLMProviderConfig.Provider.choices`.

**Logging.** Every call writes exactly one `LLMCallLog` row, success or failure (provider error, or a response
that isn't valid JSON), with the prompt, response, model, token counts, duration, the triggering user and a
scope (`datasource`, `table`, `column`, `kpi`, `query_exec`, …) that the AI Logs tab resolves into a link
(`apps/llm/scope_resolver.py`). Callers never handle logging themselves.

**Images (vision).** `generate_structured(images=[{"media_type", "data"}])` sends up to 5 base64 images
(`image/png`, `image/jpeg`, `image/webp`, `image/gif`) with the prompt — used by the Document Analyst for image
documents ([`DATASOURCE_KNOWLEDGE.md`](./DATASOURCE_KNOWLEDGE.md) §12). Each provider family gets its own content
block shape; the base64 payload is kept out of the log. A model without vision fails at the provider call and is
logged like any other failure.

**Temperature.** Calls default to `temperature=0.2`. OpenAI reasoning models (`o1`, `o3`, `o4`, `gpt-5`
prefixes) reject a custom temperature, so it is not sent for them; if a provider still rejects the parameter, the
call is retried once without it. The same applies to Azure OpenAI deployments. Claude calls never send it:
current Claude models reject `temperature` outright (their thinking is adaptive and always on).

**JSON mode.** OpenAI/Azure calls use `response_format={"type": "json_object"}`, which requires the word "json"
to appear in the messages; `_ensure_json_mentioned()` appends an instruction when a prompt lacks it.

## 2. Why Azure OpenAI needs more than an API key

Plain OpenAI needs an API key and a model name. **Azure OpenAI's client additionally requires:**

- an **endpoint** — the resource's URL, e.g. `https://<resource>.openai.azure.com/`;
- a **deployment name** — Azure's indirection layer: you call a deployment, not a model directly; the deployment
  is configured on the Azure side to point at a specific model version;
- an **API version** — a date-stamped string (e.g. `2024-10-21`); Azure versions its OpenAI-compatible API
  independently of OpenAI.

These are stored as three plain fields on `LLMProviderConfig`, only meaningful when `provider == azure_openai`
(§3.1). There is no global default deployment name — deployment names are chosen per Azure resource — so
`resolved_model()` returns `azure_deployment` and the deployment must be set.

## 3. Backend

### 3.1 `LLMProviderConfig`

```python
class Provider(models.TextChoices):
    CLAUDE = "claude", "Claude (Anthropic)"
    CHATGPT = "chatgpt", "ChatGPT (OpenAI)"
    AZURE_OPENAI = "azure_openai", "Azure OpenAI"

# Azure OpenAI-only; blank for the other providers.
azure_endpoint = models.CharField(max_length=255, blank=True, default="")
azure_deployment = models.CharField(max_length=255, blank=True, default="")
azure_api_version = models.CharField(max_length=20, blank=True, default="")
```

The Azure fields live directly on the model rather than in a separate one-to-one table — narrowly-scoped
nullable fields for a single provider's extra shape.

### 3.2 `client.py`

`_call_chatgpt` and `_call_azure_openai` share `_call_openai_compatible(client, model, prompt, temperature, images)`
— same `response_format`, same temperature handling, same response shape; only the client construction differs:

```python
def _call_chatgpt(config, prompt, temperature, images=None):
    client = openai.OpenAI(api_key=config.api_key_encrypted)
    return _call_openai_compatible(client, config.resolved_model(), prompt, temperature, images)


def _call_azure_openai(config, prompt, temperature, images=None):
    client = openai.AzureOpenAI(
        api_key=config.api_key_encrypted,
        azure_endpoint=config.azure_endpoint,
        api_version=config.azure_api_version,
    )
    # For Azure, the SDK's "model" is the deployment name.
    return _call_openai_compatible(client, config.resolved_model(), prompt, temperature, images)
```

`_call_claude` uses `anthropic.Anthropic(...).messages.create(model, max_tokens=CLAUDE_MAX_TOKENS, messages)`
(16,000: thinking tokens count against `max_tokens`, so the cap leaves room for both reasoning and answer;
`_stream_claude` uses the same cap).
Every `_call_*` returns `{text, model, prompt_tokens, completion_tokens}`.

### 3.3 API

| Method & path | Purpose |
|---|---|
| `GET, POST /api/v1/projects/{id}/llm-configs/` | List / create a project's provider configurations |
| `PATCH, DELETE /api/v1/llm-configs/{id}/` | Update / delete one configuration |
| `GET /api/v1/projects/{id}/llm-logs/` | AI Logs (paginated, filterable) |
| `GET /api/v1/projects/{id}/llm-logs/filter-options/` | Values for the AI Logs filters |

`LLMProviderConfigSerializer` exposes `provider`, `api_key` (**write-only**), `has_key` (read-only boolean),
`default_model`, `azure_endpoint`, `azure_deployment`, `azure_api_version`, `is_active`. The API key is never
returned; a `PATCH` without `api_key` keeps the stored one. The Azure fields are configuration, not secrets, and
round-trip normally.

Permissions: module `project_settings` — reading needs `view`, any write needs `manage` (the verb that reaches
secrets), see [`ROLES_AND_PERMISSIONS.md`](./ROLES_AND_PERMISSIONS.md).

### 3.4 Tests

`apps/llm/tests.py`: dispatch per provider (including `test_azure_openai_is_dispatched_when_configured`), the
"prefer Claude when several are active" tie-break, reasoning-model temperature handling, `AzureOpenAiTests`
(temperature handling and the `openai.AzureOpenAI` constructor arguments `api_key`/`azure_endpoint`/`api_version`),
code-fence stripping, and the config API (including the Azure fields round-trip). Provider HTTP calls are mocked.

## 4. Frontend

Project **Settings → AI** (`app/(app)/orgs/[orgSlug]/projects/[projectId]/settings/ai-settings.tsx`): a
`PROVIDERS` array drives one `ProviderRow` per provider, each with an API-key input (shows whether a key is
stored, never the key), an active checkbox, and either a **Model** input (Claude, ChatGPT) or the three Azure
inputs — **Endpoint**, **Deployment**, **API version** — for Azure OpenAI. Types: `types/llm.ts`
(`LLMProvider = "claude" | "chatgpt" | "azure_openai"`); actions: `lib/actions/llm.ts`. Tested in
`ai-settings.test.tsx`. The **AI Logs** tab of the same screen lists `LLMCallLog` rows.

## 5. Adding another provider

The pattern above generalizes: a new `Provider` choice, any extra configuration fields on `LLMProviderConfig`,
a `_call_<provider>` (and `_stream_<provider>`) returning the common result dict, a branch in `_dispatch` /
`_dispatch_stream`, serializer fields, and a `ProviderRow` variant in `ai-settings.tsx`. Agent modules,
`LLMCallLog` and `QueryExec.llm_provider` pick it up without change.

## 6. Not yet implemented

- **Claude through a cloud platform** (AWS Bedrock, Google Vertex AI, Microsoft Foundry): the `claude` provider
  calls the Anthropic API directly. Each cloud route needs its own credentials shape (e.g. AWS
  credentials/region; GCP project/region/service account) and SDK, following §5.
- **Real Azure OpenAI calls in automated tests**: `_call_azure_openai` is verified against a mocked
  `openai.AzureOpenAI`, like `_call_chatgpt`; an end-to-end call needs a provisioned Azure resource and deployment.
