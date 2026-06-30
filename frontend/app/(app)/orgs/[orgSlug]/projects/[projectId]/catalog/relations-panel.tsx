"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { StatusPill } from "@/components/ui/status-pill";
import { SortableTh, sortRows, useTableSort } from "@/components/ui/table-sort";
import { useImportRelations, useRelations, useUpdateRelation, useValidateAllRelations } from "@/hooks/useCatalog";
import type { DsColumn, RelationshipRole, TableRelation } from "@/types/catalog";
import { AddRelationDialog } from "./add-relation-dialog";

const ROLE_OPTIONS: RelationshipRole[] = [
  "unknown",
  "fact_to_dimension",
  "dimension_hierarchy",
  "lookup",
  "self_referencing",
];

type SortKey = "from" | "to" | "relation_type" | "relationship_role" | "confidence" | "source" | "is_validated";

// "From"/"To" render table name over column name, so they sort by the pair —
// grouping every relation of one table together, then by column within it.
const SORT_ACCESSORS = {
  from: (r: TableRelation) => `${r.from_table_name}.${r.from_column_name}`,
  to: (r: TableRelation) => `${r.to_table_name}.${r.to_column_name}`,
  relation_type: (r: TableRelation) => r.relation_type,
  relationship_role: (r: TableRelation) => r.relationship_role,
  confidence: (r: TableRelation) => r.confidence,
  source: (r: TableRelation) => r.source,
  is_validated: (r: TableRelation) => r.is_validated,
};

export function RelationsPanel({
  tableId,
  datasourceId,
  columns,
}: {
  tableId: number;
  datasourceId: number;
  columns: DsColumn[];
}) {
  const { data: relations, isLoading, error } = useRelations(tableId);
  const [importOpen, setImportOpen] = useState(false);
  const [addOpen, setAddOpen] = useState(false);
  const validateAll = useValidateAllRelations(tableId);
  const [validateMessage, setValidateMessage] = useState<string | null>(null);
  const [validateError, setValidateError] = useState<string | null>(null);
  const { sort, toggleSort } = useTableSort<SortKey>();

  if (isLoading) return <p className="text-sm text-muted-foreground">Loading…</p>;
  if (error) {
    return <p className="text-sm text-error">{error instanceof Error ? error.message : "Failed to load relations."}</p>;
  }

  const allValidated = !relations || relations.every((r) => r.is_validated);

  const handleValidateAll = async () => {
    setValidateError(null);
    setValidateMessage(null);
    try {
      const result = await validateAll.mutateAsync();
      setValidateMessage(
        result.updated === 0 ? "All relationships were already validated." : `Validated ${result.updated} relationship${result.updated === 1 ? "" : "s"}.`
      );
    } catch (e) {
      setValidateError(e instanceof Error ? e.message : "Failed to validate relationships.");
    }
  };

  return (
    <div className="space-y-4">
      {validateMessage && (
        <div className="rounded-lg border border-success/30 bg-success/10 px-3 py-2 text-sm text-success">
          {validateMessage}
        </div>
      )}
      {validateError && (
        <div className="rounded-lg border border-error/30 bg-error/10 px-3 py-2 text-sm text-error">{validateError}</div>
      )}
      <div className="flex justify-end gap-2">
        <Button
          variant="secondary"
          onClick={handleValidateAll}
          disabled={!relations || relations.length === 0 || allValidated || validateAll.isPending}
        >
          {validateAll.isPending ? "Validating…" : "Validate all relationships"}
        </Button>
        <Button variant="secondary" onClick={() => setImportOpen(true)}>
          Import relations (CSV)
        </Button>
        <Button onClick={() => setAddOpen(true)}>Add relation</Button>
      </div>

      {!relations || relations.length === 0 ? (
        <p className="text-sm text-muted-foreground">No relations detected or defined yet.</p>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-border">
          <table className="w-full text-sm">
            <thead className="bg-muted text-left text-muted-foreground">
              <tr>
                <SortableTh sortKey="from" sort={sort} onToggle={toggleSort} className="px-3 py-2 font-medium">
                  From
                </SortableTh>
                <SortableTh sortKey="to" sort={sort} onToggle={toggleSort} className="px-3 py-2 font-medium">
                  To
                </SortableTh>
                <SortableTh sortKey="relation_type" sort={sort} onToggle={toggleSort} className="px-3 py-2 font-medium">
                  Type
                </SortableTh>
                <SortableTh
                  sortKey="relationship_role"
                  sort={sort}
                  onToggle={toggleSort}
                  className="px-3 py-2 font-medium"
                >
                  Role
                </SortableTh>
                <SortableTh sortKey="confidence" sort={sort} onToggle={toggleSort} className="px-3 py-2 font-medium">
                  Confidence
                </SortableTh>
                <SortableTh sortKey="source" sort={sort} onToggle={toggleSort} className="px-3 py-2 font-medium">
                  Source
                </SortableTh>
                <SortableTh sortKey="is_validated" sort={sort} onToggle={toggleSort} className="px-3 py-2 font-medium">
                  Validated
                </SortableTh>
              </tr>
            </thead>
            <tbody>
              {sortRows(relations, sort, SORT_ACCESSORS).map((relation) => (
                <RelationRow key={relation.id} tableId={tableId} relation={relation} />
              ))}
            </tbody>
          </table>
        </div>
      )}

      <ImportRelationsDialog
        open={importOpen}
        onOpenChange={setImportOpen}
        tableId={tableId}
        datasourceId={datasourceId}
      />
      <AddRelationDialog
        open={addOpen}
        onOpenChange={setAddOpen}
        tableId={tableId}
        datasourceId={datasourceId}
        fromColumns={columns}
      />
    </div>
  );
}

function RelationRow({ tableId, relation }: { tableId: number; relation: TableRelation }) {
  const updateRelation = useUpdateRelation(tableId);

  return (
    <tr className="border-t border-border">
      <td className="px-3 py-2 text-foreground">
        <div className="text-xs text-muted-foreground">{relation.from_table_name}</div>
        {relation.from_column_name}
      </td>
      <td className="px-3 py-2 text-foreground">
        <div className="text-xs text-muted-foreground">{relation.to_table_name}</div>
        {relation.to_column_name}
      </td>
      <td className="px-3 py-2 text-muted-foreground">{relation.relation_type}</td>
      <td className="px-3 py-2">
        <select
          value={relation.relationship_role}
          onChange={(e) =>
            updateRelation.mutate({
              relationId: relation.id,
              input: { relationship_role: e.target.value as RelationshipRole },
            })
          }
          className="rounded-md border border-border bg-background px-2 py-1 text-xs text-foreground"
        >
          {ROLE_OPTIONS.map((role) => (
            <option key={role} value={role}>
              {role}
            </option>
          ))}
        </select>
      </td>
      <td className="px-3 py-2 text-muted-foreground">
        {relation.confidence !== null ? `${Math.round(relation.confidence * 100)}%` : "—"}
      </td>
      <td className="px-3 py-2">
        <StatusPill tone="neutral">{relation.source}</StatusPill>
      </td>
      <td className="px-3 py-2">
        <input
          type="checkbox"
          checked={relation.is_validated}
          onChange={(e) =>
            updateRelation.mutate({ relationId: relation.id, input: { is_validated: e.target.checked } })
          }
        />
      </td>
    </tr>
  );
}

function ImportRelationsDialog({
  open,
  onOpenChange,
  tableId,
  datasourceId,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  tableId: number;
  datasourceId: number;
}) {
  const importRelations = useImportRelations(datasourceId, tableId);
  const [file, setFile] = useState<File | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<{ created: number; errors: { row: number; error: string }[] } | null>(null);

  const handleImport = async () => {
    if (!file) return;
    setError(null);
    setResult(null);
    const formData = new FormData();
    formData.set("file", file);
    try {
      const data = await importRelations.mutateAsync(formData);
      setResult(data);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Import failed.");
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange} title="Import relations from CSV">
      <div className="space-y-4">
        <p className="text-sm text-muted-foreground">
          Columns: from_schema, from_table, from_column, to_schema, to_table, to_column, relation_type (optional).
        </p>
        {error && (
          <div role="alert" className="rounded-lg border border-error/30 bg-error/10 px-3 py-2 text-sm text-error">
            {error}
          </div>
        )}
        {result && (
          <div className="rounded-lg border border-success/30 bg-success/10 px-3 py-2 text-sm text-success">
            Created {result.created} relation{result.created === 1 ? "" : "s"}.
            {result.errors.length > 0 && ` ${result.errors.length} row(s) had errors.`}
          </div>
        )}
        <input type="file" accept=".csv" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={() => onOpenChange(false)}>
            Close
          </Button>
          <Button onClick={handleImport} disabled={!file || importRelations.isPending}>
            {importRelations.isPending ? "Importing…" : "Import"}
          </Button>
        </div>
      </div>
    </Dialog>
  );
}
