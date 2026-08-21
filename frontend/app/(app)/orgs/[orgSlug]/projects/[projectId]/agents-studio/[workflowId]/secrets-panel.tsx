"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { useCreateSecret, useDeleteSecret, useSecrets } from "@/hooks/useAgentsStudio";

// The Secrets panel —
// project-scoped secrets an HTTP Tool node references as {{secrets.NAME}} rather
// than hard-coding a credential in its config. Values are write-only: once
// saved, only the name is ever shown again (the value is encrypted at rest and
// never returned by the API).
export function SecretsPanel({ projectId }: { projectId: number }) {
  const secrets = useSecrets(projectId, true);
  const createSecret = useCreateSecret(projectId);
  const deleteSecret = useDeleteSecret(projectId);

  const [name, setName] = useState("");
  const [value, setValue] = useState("");
  const [error, setError] = useState<string | null>(null);

  const nameIsValid = /^[A-Za-z0-9_-]+$/.test(name);

  const save = async () => {
    setError(null);
    try {
      await createSecret.mutateAsync({ name, value });
      setName("");
      setValue("");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to save the secret.");
    }
  };

  return (
    <div className="space-y-2">
      <p className="text-xs font-semibold text-foreground">Secrets</p>
      <p className="text-[10px] text-muted-foreground">
        Reference these in an HTTP Tool&apos;s URL, headers or body as{" "}
        <code className="rounded bg-muted px-1">{"{{secrets.NAME}}"}</code>. Values are encrypted and never shown
        again after saving.
      </p>
      <div className="space-y-1.5">
        <input
          data-testid="secret-name"
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder="NAME (letters, digits, _ or -)"
          className="w-full rounded-md border border-border bg-background px-2 py-1 text-[11px] text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
        />
        <div className="flex items-center gap-1.5">
          <input
            data-testid="secret-value"
            type="password"
            value={value}
            onChange={(e) => setValue(e.target.value)}
            placeholder="Value"
            className="min-w-0 flex-1 rounded-md border border-border bg-background px-2 py-1 text-[11px] text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
          />
          <Button
            data-testid="secret-save"
            onClick={save}
            disabled={!nameIsValid || !value || createSecret.isPending}
          >
            {createSecret.isPending ? "Saving…" : "Add"}
          </Button>
        </div>
        {name.length > 0 && !nameIsValid && (
          <p className="text-[10px] text-error">Name may only contain letters, digits, underscores and dashes.</p>
        )}
        {error && <p className="text-[11px] text-error">{error}</p>}
      </div>
      {(secrets.data?.length ?? 0) === 0 ? (
        <p className="text-[11px] text-muted-foreground">
          {secrets.isLoading ? "Loading…" : "No secrets yet."}
        </p>
      ) : (
        <ul className="modern-scrollbar max-h-56 space-y-1 overflow-y-auto">
          {secrets.data?.map((s) => (
            <li
              key={s.id}
              data-testid="secret-row"
              className="flex items-center gap-2 rounded-md border border-border px-2 py-1.5 text-[11px]"
            >
              <span className="min-w-0 flex-1 truncate font-mono text-foreground">{s.name}</span>
              <span className="shrink-0 text-muted-foreground">set</span>
              <button
                type="button"
                data-testid="secret-delete"
                onClick={() => deleteSecret.mutate(s.id)}
                disabled={deleteSecret.isPending}
                className="shrink-0 text-error hover:underline disabled:opacity-50"
              >
                Delete
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
