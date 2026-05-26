"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { StatusPill } from "@/components/ui/status-pill";
import { createLLMConfig, updateLLMConfig } from "@/lib/actions/llm";
import type { LLMProvider, LLMProviderConfig } from "@/types/llm";

const PROVIDERS: { value: LLMProvider; label: string; defaultModel: string }[] = [
  { value: "claude", label: "Claude (Anthropic)", defaultModel: "claude-sonnet-4-5" },
  { value: "chatgpt", label: "ChatGPT (OpenAI)", defaultModel: "gpt-4o" },
  { value: "azure_openai", label: "Azure OpenAI", defaultModel: "" },
];

export function AISettings({
  orgSlug,
  projectId,
  configs,
  canManage,
}: {
  orgSlug: string;
  projectId: number;
  configs: LLMProviderConfig[];
  canManage: boolean;
}) {
  return (
    <div className="space-y-6">
      <p className="text-sm text-muted-foreground">
        Configure the LLM provider(s) used for AI Documentation in Schema Explorer. Keys are encrypted at rest and
        never displayed again after saving. When multiple providers are active, Claude is used by default.
      </p>
      <div className="space-y-4">
        {PROVIDERS.map((p) => (
          <ProviderRow
            key={p.value}
            orgSlug={orgSlug}
            projectId={projectId}
            provider={p.value}
            label={p.label}
            defaultModel={p.defaultModel}
            config={configs.find((c) => c.provider === p.value) ?? null}
            canManage={canManage}
          />
        ))}
      </div>
    </div>
  );
}

function ProviderRow({
  orgSlug,
  projectId,
  provider,
  label,
  defaultModel,
  config,
  canManage,
}: {
  orgSlug: string;
  projectId: number;
  provider: LLMProvider;
  label: string;
  defaultModel: string;
  config: LLMProviderConfig | null;
  canManage: boolean;
}) {
  const router = useRouter();
  const isAzure = provider === "azure_openai";
  const [apiKey, setApiKey] = useState("");
  const [model, setModel] = useState(config?.default_model ?? "");
  const [azureEndpoint, setAzureEndpoint] = useState(config?.azure_endpoint ?? "");
  const [azureDeployment, setAzureDeployment] = useState(config?.azure_deployment ?? "");
  const [azureApiVersion, setAzureApiVersion] = useState(config?.azure_api_version ?? "");
  const [isActive, setIsActive] = useState(config?.is_active ?? true);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [savedMessage, setSavedMessage] = useState<string | null>(null);

  const handleSave = async () => {
    setSubmitting(true);
    setError(null);
    setSavedMessage(null);
    const fields = isAzure
      ? {
          azure_endpoint: azureEndpoint,
          azure_deployment: azureDeployment,
          azure_api_version: azureApiVersion,
        }
      : { default_model: model };
    const result = config
      ? await updateLLMConfig(orgSlug, projectId, config.id, {
          ...(apiKey ? { api_key: apiKey } : {}),
          ...fields,
          is_active: isActive,
        })
      : await createLLMConfig(orgSlug, projectId, {
          provider,
          api_key: apiKey,
          ...fields,
          is_active: isActive,
        });
    setSubmitting(false);
    if (!result.ok) {
      setError(result.error);
      return;
    }
    setApiKey("");
    setSavedMessage("Saved.");
    router.refresh();
  };

  return (
    <div className="rounded-lg border border-border p-4">
      <div className="flex items-center justify-between gap-4">
        <div className="flex items-center gap-2">
          <h3 className="font-medium text-foreground">{label}</h3>
          {config?.has_key ? (
            <StatusPill tone={config.is_active ? "success" : "neutral"}>
              {config.is_active ? "configured" : "configured (inactive)"}
            </StatusPill>
          ) : (
            <StatusPill tone="neutral">not configured</StatusPill>
          )}
        </div>
      </div>

      {canManage ? (
        <div className="mt-3 space-y-3">
          {error && <p className="text-sm text-error">{error}</p>}
          {savedMessage && <p className="text-sm text-success">{savedMessage}</p>}
          <div className="space-y-1">
            <label htmlFor={`${provider}-api-key`} className="text-sm font-medium text-foreground">
              API key
            </label>
            <Input
              id={`${provider}-api-key`}
              type="password"
              placeholder={config?.has_key ? "•••••••••••••••• (leave blank to keep current key)" : "sk-..."}
              value={apiKey}
              onChange={(e) => setApiKey(e.target.value)}
              autoComplete="off"
            />
          </div>
          {isAzure ? (
            <>
              <div className="space-y-1">
                <label htmlFor={`${provider}-endpoint`} className="text-sm font-medium text-foreground">
                  Endpoint
                </label>
                <Input
                  id={`${provider}-endpoint`}
                  placeholder="https://<resource>.openai.azure.com/"
                  value={azureEndpoint}
                  onChange={(e) => setAzureEndpoint(e.target.value)}
                />
              </div>
              <div className="space-y-1">
                <label htmlFor={`${provider}-deployment`} className="text-sm font-medium text-foreground">
                  Deployment name
                </label>
                <Input
                  id={`${provider}-deployment`}
                  placeholder="e.g. gpt-4o-deployment"
                  value={azureDeployment}
                  onChange={(e) => setAzureDeployment(e.target.value)}
                />
              </div>
              <div className="space-y-1">
                <label htmlFor={`${provider}-api-version`} className="text-sm font-medium text-foreground">
                  API version
                </label>
                <Input
                  id={`${provider}-api-version`}
                  placeholder="e.g. 2024-10-21"
                  value={azureApiVersion}
                  onChange={(e) => setAzureApiVersion(e.target.value)}
                />
              </div>
            </>
          ) : (
            <div className="space-y-1">
              <label htmlFor={`${provider}-model`} className="text-sm font-medium text-foreground">
                Model
              </label>
              <Input
                id={`${provider}-model`}
                placeholder={defaultModel}
                value={model}
                onChange={(e) => setModel(e.target.value)}
              />
            </div>
          )}
          <label className="flex items-center gap-2 text-sm text-foreground">
            <input type="checkbox" checked={isActive} onChange={(e) => setIsActive(e.target.checked)} />
            Active
          </label>
          <Button
            onClick={handleSave}
            disabled={
              submitting ||
              (!config?.has_key && !apiKey) ||
              (isAzure && (!azureEndpoint.trim() || !azureDeployment.trim()))
            }
          >
            {submitting ? "Saving…" : "Save"}
          </Button>
        </div>
      ) : (
        <p className="mt-2 text-sm text-muted-foreground">Only project owners/admins can manage AI provider keys.</p>
      )}
    </div>
  );
}
