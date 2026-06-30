"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Drawer } from "@/components/ui/drawer";
import { useTriggerNarrateColumn, useUpdateColumn } from "@/hooks/useCatalog";
import type { DsColumn } from "@/types/catalog";
import { AiDescriptionPanel } from "./ai-description-panel";

export function ColumnDrawer({
  tableId,
  column,
  onClose,
  polling,
  onStartPolling,
}: {
  tableId: number;
  column: DsColumn;
  onClose: () => void;
  polling: boolean;
  onStartPolling: () => void;
}) {
  const updateColumn = useUpdateColumn(tableId);
  const narrateColumn = useTriggerNarrateColumn(tableId);
  const [description, setDescription] = useState(column.description);
  const [error, setError] = useState<string | null>(null);

  const handleSave = async () => {
    setError(null);
    try {
      await updateColumn.mutateAsync({
        columnId: column.id,
        input: { description, description_source: "manual" },
      });
      onClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to save.");
    }
  };

  const handleAcceptDescription = async () => {
    setError(null);
    try {
      await updateColumn.mutateAsync({
        columnId: column.id,
        input: { description: column.ai_description, description_source: "generated" },
      });
      setDescription(column.ai_description);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to accept description.");
    }
  };

  const handleNarrateColumn = async () => {
    setError(null);
    try {
      await narrateColumn.mutateAsync(column.id);
      onStartPolling();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to trigger AI description.");
    }
  };

  const stats = column.profiling_stats;

  return (
    <Drawer open onOpenChange={(open) => !open && onClose()} title={column.name}>
      <div className="space-y-4">
        {error && (
          <div role="alert" className="rounded-lg border border-error/30 bg-error/10 px-3 py-2 text-sm text-error">
            {error}
          </div>
        )}

        <div className="grid grid-cols-2 gap-3 text-sm">
          <StatTile
            label="Null count"
            value={stats?.null_count ?? "—"}
            subtext={column.null_percentage !== null ? `${column.null_percentage}%` : undefined}
          />
          <StatTile
            label="Distinct count"
            value={stats?.distinct_count ?? "—"}
            subtext={column.distinct_percentage !== null ? `${column.distinct_percentage}%` : undefined}
          />
          <StatTile label="Min" value={stats?.min ?? "—"} />
          <StatTile label="Max" value={stats?.max ?? "—"} />
        </div>

        {stats?.distinct_values && stats.distinct_values.length > 0 && (
          <div className="flex flex-wrap gap-1">
            {stats.distinct_values.map((value) => (
              <span key={String(value)} className="rounded-full bg-muted px-2 py-0.5 text-xs text-muted-foreground">
                {String(value)}
              </span>
            ))}
          </div>
        )}

        <div className="space-y-1">
          <label htmlFor="column-description" className="text-sm font-medium text-foreground">
            Description
          </label>
          <textarea
            id="column-description"
            rows={4}
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
          />
          <AiDescriptionPanel
            aiDescription={column.ai_description}
            onAccept={handleAcceptDescription}
            onRegenerate={handleNarrateColumn}
            isAccepting={updateColumn.isPending}
            isRegenerating={narrateColumn.isPending || polling}
            generateLabel="Describe column"
            regenerateLabel="Describe column again"
          />
        </div>

        <div className="flex justify-end gap-2 pt-2">
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={handleSave} disabled={updateColumn.isPending}>
            {updateColumn.isPending ? "Saving…" : "Save"}
          </Button>
        </div>
      </div>
    </Drawer>
  );
}

function StatTile({ label, value, subtext }: { label: string; value: string | number; subtext?: string }) {
  return (
    <div className="rounded-lg border border-border p-2">
      <p className="text-xs text-muted-foreground">{label}</p>
      <p className="font-medium text-foreground">{value}</p>
      {subtext && <p className="text-xs text-muted-foreground">{subtext}</p>}
    </div>
  );
}
