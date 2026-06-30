"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import {
  useTriggerNarrateColumn,
  useTriggerNarrateTable,
  useUpdateColumn,
  useUpdateTable,
} from "@/hooks/useCatalog";
import type { PendingColumnItem, PendingTableItem } from "@/types/catalog";

export function PendingDescriptionsDialog({
  open,
  onOpenChange,
  tableItems,
  columnItems,
  polling,
  onStartPolling,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  tableItems: PendingTableItem[];
  columnItems: PendingColumnItem[];
  polling: boolean;
  onStartPolling: () => void;
}) {
  const [acceptedTableIds, setAcceptedTableIds] = useState<Set<number>>(new Set());
  const [acceptedColumnIds, setAcceptedColumnIds] = useState<Set<number>>(new Set());

  const visibleTables = tableItems.filter((t) => !acceptedTableIds.has(t.id));
  const visibleColumns = columnItems.filter((c) => !acceptedColumnIds.has(c.id));

  return (
    <Dialog open={open} onOpenChange={onOpenChange} title="Pending AI Descriptions" size="lg">
      <div className="max-h-[70vh] space-y-4 overflow-y-auto">
        {visibleTables.length === 0 && visibleColumns.length === 0 && (
          <p className="text-sm text-muted-foreground">No pending AI descriptions.</p>
        )}

        {visibleTables.length > 0 && (
          <div className="space-y-3">
            <h3 className="text-sm font-medium text-foreground">Tables ({visibleTables.length})</h3>
            {visibleTables.map((item) => (
              <PendingTableRow
                key={item.id}
                item={item}
                polling={polling}
                onStartPolling={onStartPolling}
                onAccepted={() => setAcceptedTableIds((prev) => new Set(prev).add(item.id))}
              />
            ))}
          </div>
        )}

        {visibleColumns.length > 0 && (
          <div className="space-y-3">
            <h3 className="text-sm font-medium text-foreground">Columns ({visibleColumns.length})</h3>
            {visibleColumns.map((item) => (
              <PendingColumnRow
                key={item.id}
                item={item}
                polling={polling}
                onStartPolling={onStartPolling}
                onAccepted={() => setAcceptedColumnIds((prev) => new Set(prev).add(item.id))}
              />
            ))}
          </div>
        )}

        <div className="flex justify-end">
          <Button variant="secondary" onClick={() => onOpenChange(false)}>
            Close
          </Button>
        </div>
      </div>
    </Dialog>
  );
}

function PendingTableRow({
  item,
  polling,
  onStartPolling,
  onAccepted,
}: {
  item: PendingTableItem;
  polling: boolean;
  onStartPolling: () => void;
  onAccepted: () => void;
}) {
  const updateTable = useUpdateTable(item.id);
  const narrateTable = useTriggerNarrateTable(item.id);
  const [text, setText] = useState(item.ai_description);
  const [hasEdited, setHasEdited] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!hasEdited) setText(item.ai_description);
  }, [item.ai_description, hasEdited]);

  const handleAccept = async () => {
    setError(null);
    try {
      const edited = text.trim() !== item.ai_description.trim();
      await updateTable.mutateAsync({ description: text, description_source: edited ? "manual" : "generated" });
      onAccepted();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to accept description.");
    }
  };

  const handleRegenerate = async () => {
    setError(null);
    try {
      await narrateTable.mutateAsync();
      onStartPolling();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to trigger regeneration.");
    }
  };

  return (
    <div className="rounded-lg border border-border p-3">
      <p className="mb-2 text-sm font-medium text-foreground">
        {item.schema_name}.{item.table_name}
      </p>
      {error && <p className="mb-2 text-sm text-error">{error}</p>}
      <textarea
        rows={3}
        value={text}
        onChange={(e) => {
          setText(e.target.value);
          setHasEdited(true);
        }}
        className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
      />
      <div className="mt-2 flex gap-2">
        <Button onClick={handleAccept} disabled={updateTable.isPending}>
          {updateTable.isPending ? "Accepting…" : "Accept"}
        </Button>
        <Button variant="secondary" onClick={handleRegenerate} disabled={narrateTable.isPending || polling}>
          {narrateTable.isPending ? "Queuing…" : polling ? "Regenerating…" : "Regenerate"}
        </Button>
      </div>
    </div>
  );
}

function PendingColumnRow({
  item,
  polling,
  onStartPolling,
  onAccepted,
}: {
  item: PendingColumnItem;
  polling: boolean;
  onStartPolling: () => void;
  onAccepted: () => void;
}) {
  const updateColumn = useUpdateColumn(item.ds_table);
  const narrateColumn = useTriggerNarrateColumn(item.ds_table);
  const [text, setText] = useState(item.ai_description);
  const [hasEdited, setHasEdited] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!hasEdited) setText(item.ai_description);
  }, [item.ai_description, hasEdited]);

  const handleAccept = async () => {
    setError(null);
    try {
      const edited = text.trim() !== item.ai_description.trim();
      await updateColumn.mutateAsync({
        columnId: item.id,
        input: { description: text, description_source: edited ? "manual" : "generated" },
      });
      onAccepted();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to accept description.");
    }
  };

  const handleRegenerate = async () => {
    setError(null);
    try {
      await narrateColumn.mutateAsync(item.id);
      onStartPolling();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to trigger regeneration.");
    }
  };

  return (
    <div className="rounded-lg border border-border p-3">
      <p className="mb-2 text-sm font-medium text-foreground">
        {item.schema_name}.{item.table_name} <span className="text-muted-foreground">·</span> {item.name}
      </p>
      {error && <p className="mb-2 text-sm text-error">{error}</p>}
      <textarea
        rows={2}
        value={text}
        onChange={(e) => {
          setText(e.target.value);
          setHasEdited(true);
        }}
        className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
      />
      <div className="mt-2 flex gap-2">
        <Button onClick={handleAccept} disabled={updateColumn.isPending}>
          {updateColumn.isPending ? "Accepting…" : "Accept"}
        </Button>
        <Button variant="secondary" onClick={handleRegenerate} disabled={narrateColumn.isPending || polling}>
          {narrateColumn.isPending ? "Queuing…" : polling ? "Regenerating…" : "Regenerate"}
        </Button>
      </div>
    </div>
  );
}
