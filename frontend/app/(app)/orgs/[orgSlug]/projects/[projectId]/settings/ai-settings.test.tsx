import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { LLMProviderConfig } from "@/types/llm";
import { AISettings } from "./ai-settings";

const mockRefresh = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ refresh: mockRefresh }),
}));

const mockCreateLLMConfig = vi.fn();
const mockUpdateLLMConfig = vi.fn();
vi.mock("@/lib/actions/llm", () => ({
  createLLMConfig: (...args: unknown[]) => mockCreateLLMConfig(...args),
  updateLLMConfig: (...args: unknown[]) => mockUpdateLLMConfig(...args),
}));

function config(overrides: Partial<LLMProviderConfig> = {}): LLMProviderConfig {
  return {
    id: 1,
    project: 3,
    provider: "azure_openai",
    has_key: true,
    default_model: "",
    azure_endpoint: "https://acme.openai.azure.com/",
    azure_deployment: "gpt-4o-deployment",
    azure_api_version: "2024-10-21",
    is_active: true,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    ...overrides,
  };
}

describe("AISettings", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("renders a row per provider, including Azure OpenAI", () => {
    render(<AISettings orgSlug="acme" projectId={3} configs={[]} canManage={true} />);
    expect(screen.getByText("Claude (Anthropic)")).toBeInTheDocument();
    expect(screen.getByText("ChatGPT (OpenAI)")).toBeInTheDocument();
    expect(screen.getByText("Azure OpenAI")).toBeInTheDocument();
  });

  it("shows Endpoint/Deployment name/API version fields for Azure OpenAI instead of Model", () => {
    render(<AISettings orgSlug="acme" projectId={3} configs={[]} canManage={true} />);
    expect(screen.getByLabelText("Endpoint")).toBeInTheDocument();
    expect(screen.getByLabelText("Deployment name")).toBeInTheDocument();
    expect(screen.getByLabelText("API version")).toBeInTheDocument();
  });

  it("shows a Model field for Claude and ChatGPT, not the Azure-only fields", () => {
    render(<AISettings orgSlug="acme" projectId={3} configs={[]} canManage={true} />);
    const modelFields = screen.getAllByLabelText("Model");
    expect(modelFields).toHaveLength(2);
  });

  it("disables Save for a new Azure OpenAI config until key, endpoint, and deployment are all filled", () => {
    render(<AISettings orgSlug="acme" projectId={3} configs={[]} canManage={true} />);
    const saveButtons = screen.getAllByRole("button", { name: "Save" });
    const azureSave = saveButtons[2];
    expect(azureSave).toBeDisabled();

    fireEvent.change(screen.getAllByLabelText("API key")[2], { target: { value: "azure-secret" } });
    expect(azureSave).toBeDisabled();

    fireEvent.change(screen.getByLabelText("Endpoint"), {
      target: { value: "https://acme.openai.azure.com/" },
    });
    expect(azureSave).toBeDisabled();

    fireEvent.change(screen.getByLabelText("Deployment name"), { target: { value: "gpt-4o-deployment" } });
    expect(azureSave).not.toBeDisabled();
  });

  it("saves a new Azure OpenAI config with azure fields, not default_model", async () => {
    mockCreateLLMConfig.mockResolvedValue({ ok: true, data: config() });
    render(<AISettings orgSlug="acme" projectId={3} configs={[]} canManage={true} />);

    fireEvent.change(screen.getAllByLabelText("API key")[2], { target: { value: "azure-secret" } });
    fireEvent.change(screen.getByLabelText("Endpoint"), {
      target: { value: "https://acme.openai.azure.com/" },
    });
    fireEvent.change(screen.getByLabelText("Deployment name"), { target: { value: "gpt-4o-deployment" } });
    fireEvent.change(screen.getByLabelText("API version"), { target: { value: "2024-10-21" } });

    const saveButtons = screen.getAllByRole("button", { name: "Save" });
    fireEvent.click(saveButtons[2]);

    await waitFor(() =>
      expect(mockCreateLLMConfig).toHaveBeenCalledWith("acme", 3, {
        provider: "azure_openai",
        api_key: "azure-secret",
        azure_endpoint: "https://acme.openai.azure.com/",
        azure_deployment: "gpt-4o-deployment",
        azure_api_version: "2024-10-21",
        is_active: true,
      })
    );
  });

  it("updates an existing Azure OpenAI config without requiring a new key", async () => {
    mockUpdateLLMConfig.mockResolvedValue({ ok: true, data: config() });
    render(<AISettings orgSlug="acme" projectId={3} configs={[config()]} canManage={true} />);

    const saveButtons = screen.getAllByRole("button", { name: "Save" });
    const azureSave = saveButtons[2];
    expect(azureSave).not.toBeDisabled();

    fireEvent.change(screen.getByLabelText("Deployment name"), { target: { value: "gpt-4o-deployment-v2" } });
    fireEvent.click(azureSave);

    await waitFor(() =>
      expect(mockUpdateLLMConfig).toHaveBeenCalledWith("acme", 3, 1, {
        azure_endpoint: "https://acme.openai.azure.com/",
        azure_deployment: "gpt-4o-deployment-v2",
        azure_api_version: "2024-10-21",
        is_active: true,
      })
    );
  });

  it("shows a read-only message instead of inputs when the user cannot manage keys", () => {
    render(<AISettings orgSlug="acme" projectId={3} configs={[]} canManage={false} />);
    expect(screen.getAllByText("Only project owners/admins can manage AI provider keys.")).toHaveLength(3);
    expect(screen.queryByLabelText("Endpoint")).not.toBeInTheDocument();
  });
});
