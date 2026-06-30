"use client";

import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { useSchemaPreview, useTables } from "@/hooks/useCatalog";
import type { TableRef } from "@/types/catalog";

function key(schemaName: string, tableName: string): string {
  return `${schemaName}::${tableName}`;
}

export function IntrospectPickerDialog({
  open,
  onOpenChange,
  datasourceId,
  onIntrospect,
  isSubmitting,
  submitError,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  datasourceId: number;
  onIntrospect: (tables: TableRef[]) => void;
  isSubmitting: boolean;
  submitError: string | null;
}) {
  const { data: preview, isLoading, error } = useSchemaPreview(datasourceId, { enabled: open });
  // Already-introspected tables — used to pre-check what's already in the catalog,
  // so resubmitting refreshes them (introspection is idempotent) instead of forcing
  // the user to re-select everything just to add a couple of new tables. Also the
  // basis for the delete-on-uncheck warning below: unchecking one of these and
  // submitting permanently deletes it (and its columns/relations/documentation)
  // from the catalog — the backend treats the submitted list as the complete
  // desired set for this datasource.
  const { data: existingTables } = useTables(datasourceId, { enabled: open });
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const seededRef = useRef(false);

  useEffect(() => {
    if (!open) {
      seededRef.current = false;
      setSelected(new Set());
      setConfirmingDelete(false);
      return;
    }
    if (!seededRef.current && existingTables) {
      setSelected(new Set(existingTables.map((t) => key(t.schema_name, t.table_name))));
      seededRef.current = true;
    }
  }, [open, existingTables]);

  const allKeys = preview?.flatMap((s) => s.tables.map((t) => key(s.schema_name, t))) ?? [];
  const allSelected = allKeys.length > 0 && allKeys.every((k) => selected.has(k));

  const toBeDeleted = (existingTables ?? []).filter((t) => !selected.has(key(t.schema_name, t.table_name)));

  const toggleAll = () => {
    setConfirmingDelete(false);
    setSelected(allSelected ? new Set() : new Set(allKeys));
  };

  const toggleSchema = (schemaName: string, tables: string[]) => {
    setConfirmingDelete(false);
    const schemaKeys = tables.map((t) => key(schemaName, t));
    const allInSchemaSelected = schemaKeys.length > 0 && schemaKeys.every((k) => selected.has(k));
    setSelected((prev) => {
      const next = new Set(prev);
      for (const k of schemaKeys) {
        if (allInSchemaSelected) next.delete(k);
        else next.add(k);
      }
      return next;
    });
  };

  const toggleTable = (schemaName: string, tableName: string) => {
    setConfirmingDelete(false);
    const k = key(schemaName, tableName);
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(k)) next.delete(k);
      else next.add(k);
      return next;
    });
  };

  const submitSelection = () => {
    const tables = Array.from(selected).map((k) => {
      const [schema_name, table_name] = k.split("::");
      return { schema_name, table_name };
    });
    onIntrospect(tables);
  };

  const handleSubmitClick = () => {
    if (toBeDeleted.length > 0 && !confirmingDelete) {
      setConfirmingDelete(true);
      return;
    }
    submitSelection();
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange} title="Select tables to introspect">
      <div className="space-y-4">
        {isLoading && <p className="text-sm text-muted-foreground">Reading schema…</p>}
        {error && (
          <p className="text-sm text-error">{error instanceof Error ? error.message : "Failed to read schema."}</p>
        )}
        {submitError && (
          <div role="alert" className="rounded-lg border border-error/30 bg-error/10 px-3 py-2 text-sm text-error">
            {submitError}
          </div>
        )}

        {preview && preview.length === 0 && (
          <p className="text-sm text-muted-foreground">
            No tables found. Check the datasource&apos;s host/database/schema settings.
          </p>
        )}

        {confirmingDelete ? (
          <div className="space-y-3">
            <div
              role="alert"
              className="rounded-lg border border-error/30 bg-error/10 px-3 py-2 text-sm text-error"
            >
              This will permanently delete {toBeDeleted.length} table{toBeDeleted.length === 1 ? "" : "s"} from the
              catalog — including their columns, relations, and any descriptions or documentation already written
              on them. This can&apos;t be undone.
            </div>
            <ul className="max-h-40 list-disc space-y-0.5 overflow-y-auto pl-5 text-sm text-foreground">
              {toBeDeleted.map((t) => (
                <li key={t.id}>
                  {t.schema_name}.{t.table_name}
                </li>
              ))}
            </ul>
          </div>
        ) : (
          preview &&
          preview.length > 0 && (
            <>
              <label className="flex items-center gap-2 text-sm font-medium text-foreground">
                <input type="checkbox" checked={allSelected} onChange={toggleAll} />
                All tables ({allKeys.length})
              </label>

              <div className="max-h-80 space-y-3 overflow-y-auto rounded-lg border border-border p-3">
                {preview.map((schemaEntry) => {
                  const schemaKeys = schemaEntry.tables.map((t) => key(schemaEntry.schema_name, t));
                  const allInSchemaSelected = schemaKeys.length > 0 && schemaKeys.every((k) => selected.has(k));
                  return (
                    <div key={schemaEntry.schema_name}>
                      <label className="flex items-center gap-2 text-sm font-medium text-foreground">
                        <input
                          type="checkbox"
                          checked={allInSchemaSelected}
                          onChange={() => toggleSchema(schemaEntry.schema_name, schemaEntry.tables)}
                        />
                        {schemaEntry.schema_name} ({schemaEntry.tables.length})
                      </label>
                      {schemaEntry.tables.length === 0 ? (
                        <p className="ml-6 mt-1 text-xs text-muted-foreground">No tables in this schema.</p>
                      ) : (
                        <div className="ml-6 mt-1 space-y-1">
                          {schemaEntry.tables.map((tableName) => (
                            <label key={tableName} className="flex items-center gap-2 text-sm text-muted-foreground">
                              <input
                                type="checkbox"
                                checked={selected.has(key(schemaEntry.schema_name, tableName))}
                                onChange={() => toggleTable(schemaEntry.schema_name, tableName)}
                              />
                              {tableName}
                            </label>
                          ))}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            </>
          )
        )}

        <div className="flex justify-end gap-2">
          <Button
            variant="secondary"
            onClick={() => (confirmingDelete ? setConfirmingDelete(false) : onOpenChange(false))}
          >
            {confirmingDelete ? "Back" : "Cancel"}
          </Button>
          <Button
            variant={confirmingDelete ? "destructive" : "primary"}
            onClick={handleSubmitClick}
            disabled={selected.size === 0 || isSubmitting}
          >
            {isSubmitting
              ? "Introspecting…"
              : confirmingDelete
                ? `Delete ${toBeDeleted.length} and introspect ${selected.size}`
                : `Introspect (${selected.size})`}
          </Button>
        </div>
      </div>
    </Dialog>
  );
}
