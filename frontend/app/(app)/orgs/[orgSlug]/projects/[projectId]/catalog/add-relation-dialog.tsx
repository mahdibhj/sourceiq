"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Select } from "@/components/ui/select";
import { useCreateRelation, useTable, useTables } from "@/hooks/useCatalog";
import type { DsColumn, RelationType } from "@/types/catalog";

const RELATION_TYPE_OPTIONS: RelationType[] = ["many_to_one", "one_to_many", "one_to_one", "many_to_many"];

// Cascading selects — same simplification as kpis' manual lineage picker
// (NEXT_STEP.md), not the fact/dim-table dialog the original spec sketched. from_column is scoped to the current table (fromColumns,
// passed down from TableDetailTab so this doesn't need its own fetch); to_column
// cascades table -> column within the same datasource.
export function AddRelationDialog({
  open,
  onOpenChange,
  tableId,
  datasourceId,
  fromColumns,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  tableId: number;
  datasourceId: number;
  fromColumns: DsColumn[];
}) {
  const { data: tables } = useTables(datasourceId, { enabled: open });
  const [fromColumnId, setFromColumnId] = useState<number | null>(null);
  const [toTableId, setToTableId] = useState<number | null>(null);
  const { data: toTable } = useTable(toTableId);
  const [toColumnId, setToColumnId] = useState<number | null>(null);
  const [relationType, setRelationType] = useState<RelationType>("many_to_one");
  const [error, setError] = useState<string | null>(null);
  const createRelation = useCreateRelation(tableId);

  const reset = () => {
    setFromColumnId(null);
    setToTableId(null);
    setToColumnId(null);
    setRelationType("many_to_one");
    setError(null);
  };

  const handleClose = () => {
    reset();
    onOpenChange(false);
  };

  const handleCreate = async () => {
    if (!fromColumnId || !toColumnId) return;
    setError(null);
    try {
      await createRelation.mutateAsync({
        from_column: fromColumnId,
        to_column: toColumnId,
        relation_type: relationType,
      });
      handleClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to create relation.");
    }
  };

  return (
    <Dialog open={open} onOpenChange={handleClose} title="Add relation">
      <div className="space-y-3 text-sm">
        {error && (
          <div role="alert" className="rounded-lg border border-error/30 bg-error/10 px-3 py-2 text-sm text-error">
            {error}
          </div>
        )}

        <div className="space-y-1">
          <label className="text-xs font-medium text-muted-foreground">From column (this table)</label>
          <Select
            value={fromColumnId ?? ""}
            onChange={(e) => setFromColumnId(e.target.value ? Number(e.target.value) : null)}
          >
            <option value="">Select a column…</option>
            {fromColumns.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </Select>
        </div>

        <div className="space-y-1">
          <label className="text-xs font-medium text-muted-foreground">To table</label>
          <Select
            value={toTableId ?? ""}
            onChange={(e) => {
              setToTableId(e.target.value ? Number(e.target.value) : null);
              setToColumnId(null);
            }}
          >
            <option value="">Select a table…</option>
            {(tables ?? []).map((t) => (
              <option key={t.id} value={t.id}>
                {t.schema_name}.{t.table_name}
              </option>
            ))}
          </Select>
        </div>

        {toTableId !== null && toTable && (
          <div className="space-y-1">
            <label className="text-xs font-medium text-muted-foreground">To column</label>
            <Select
              value={toColumnId ?? ""}
              onChange={(e) => setToColumnId(e.target.value ? Number(e.target.value) : null)}
            >
              <option value="">Select a column…</option>
              {toTable.columns.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </Select>
          </div>
        )}

        <div className="space-y-1">
          <label className="text-xs font-medium text-muted-foreground">Relation type</label>
          <Select value={relationType} onChange={(e) => setRelationType(e.target.value as RelationType)}>
            {RELATION_TYPE_OPTIONS.map((rt) => (
              <option key={rt} value={rt}>
                {rt}
              </option>
            ))}
          </Select>
        </div>

        <div className="flex justify-end gap-2 pt-2">
          <Button variant="secondary" onClick={handleClose}>
            Close
          </Button>
          <Button onClick={handleCreate} disabled={!fromColumnId || !toColumnId || createRelation.isPending}>
            {createRelation.isPending ? "Adding…" : "Add relation"}
          </Button>
        </div>
      </div>
    </Dialog>
  );
}
