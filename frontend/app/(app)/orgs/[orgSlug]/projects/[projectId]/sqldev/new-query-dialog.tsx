"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Select } from "@/components/ui/select";
import { useDatasources } from "@/hooks/useCatalog";
import { useCreateQueryExec } from "@/hooks/useSqldev";

// Pre-filled so a human can just click Create — most first prompts don't need
// hand-crafted wording, and editing pre-filled text is easier than typing
// from a blank field. Still fully editable before submit.
const DEFAULT_PROMPT = "Develop the Query";

export function NewQueryDialog({
  projectId,
  open,
  onOpenChange,
  onCreated,
}: {
  projectId: number;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onCreated: (queryExecId: number) => void;
}) {
  const { data: datasources } = useDatasources(projectId);
  const createQueryExec = useCreateQueryExec(projectId);

  const [datasourceId, setDatasourceId] = useState<string>("");
  const [prompt, setPrompt] = useState(DEFAULT_PROMPT);
  const [error, setError] = useState<string | null>(null);
  // A project with a single datasource has nothing to choose: it is selected
  // until the user picks otherwise.
  const selectedId = datasourceId || (datasources?.length === 1 ? String(datasources[0].id) : "");

  const handleSubmit = async () => {
    if (!selectedId) {
      setError("Choose a datasource first.");
      return;
    }
    setError(null);
    try {
      const queryExec = await createQueryExec.mutateAsync({
        datasource: Number(selectedId),
        prompt,
      });
      setPrompt(DEFAULT_PROMPT);
      setDatasourceId("");
      onCreated(queryExec.id);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to create query.");
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange} title="New query">
      <div className="space-y-3">
        <div>
          <label className="mb-1 block text-xs font-medium text-muted-foreground">Datasource</label>
          <Select value={selectedId} onChange={(e) => setDatasourceId(e.target.value)}>
            <option value="">Select a datasource…</option>
            {datasources?.map((ds) => (
              <option key={ds.id} value={ds.id}>
                {ds.name} ({ds.db_type.name})
              </option>
            ))}
          </Select>
        </div>
        <div>
          <label className="mb-1 block text-xs font-medium text-muted-foreground">What do you want this query to do?</label>
          <textarea
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            rows={3}
            placeholder="e.g. Get each order with the customer name and total amount, for orders placed in the last 30 days."
            className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
          />
        </div>
        {error && <p className="text-sm text-error">{error}</p>}
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button onClick={handleSubmit} disabled={createQueryExec.isPending}>
            {createQueryExec.isPending ? "Creating…" : "Create"}
          </Button>
        </div>
      </div>
    </Dialog>
  );
}
