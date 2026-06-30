"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { useDeleteSmallTables, useSmallTablesCount } from "@/hooks/useCatalog";

// "max_rows" is inclusive (row_count <= X) so the default X = 0 reproduces
// the original "empty tables only" behavior this feature generalized from —
// worded as "X rows or fewer" here rather than "less than X" to stay honest
// about that.
export function DeleteSmallTablesDialog({
  open,
  onOpenChange,
  datasourceId,
  onDeleted,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  datasourceId: number;
  onDeleted: (count: number) => void;
}) {
  const [maxRowsInput, setMaxRowsInput] = useState("0");
  const [error, setError] = useState<string | null>(null);
  const maxRows = Number(maxRowsInput);
  const isValid = maxRowsInput.trim() !== "" && Number.isInteger(maxRows) && maxRows >= 0;

  const { data: preview, isLoading: isCounting } = useSmallTablesCount(datasourceId, maxRows, {
    enabled: open && isValid,
  });
  const deleteSmallTables = useDeleteSmallTables(datasourceId);

  const handleClose = () => {
    setMaxRowsInput("0");
    setError(null);
    onOpenChange(false);
  };

  const handleDelete = async () => {
    setError(null);
    try {
      const result = await deleteSmallTables.mutateAsync(maxRows);
      onDeleted(result.count);
      handleClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to delete tables.");
    }
  };

  return (
    <Dialog open={open} onOpenChange={handleClose} title="Delete tables with few rows">
      <div className="space-y-3 text-sm">
        {error && (
          <div role="alert" className="rounded-lg border border-error/30 bg-error/10 px-3 py-2 text-sm text-error">
            {error}
          </div>
        )}

        <div className="space-y-1">
          <label className="text-xs font-medium text-muted-foreground">
            Delete every profiled table with this many rows or fewer
          </label>
          <Input
            type="number"
            min={0}
            step={1}
            value={maxRowsInput}
            onChange={(e) => setMaxRowsInput(e.target.value)}
          />
          {!isValid && <p className="text-xs text-error">Enter a whole number, 0 or more.</p>}
        </div>

        {isValid && (
          <p className="text-sm text-foreground">
            {isCounting
              ? "Counting matching tables…"
              : `This will permanently delete ${preview?.count ?? 0} table${preview?.count === 1 ? "" : "s"} (and their columns/relations).`}
          </p>
        )}

        <div className="flex justify-end gap-2 pt-2">
          <Button variant="secondary" onClick={handleClose}>
            Cancel
          </Button>
          <Button
            variant="destructive"
            onClick={handleDelete}
            disabled={!isValid || isCounting || !preview?.count || deleteSmallTables.isPending}
          >
            {deleteSmallTables.isPending ? "Deleting…" : `Delete ${preview?.count ?? 0} table${preview?.count === 1 ? "" : "s"}`}
          </Button>
        </div>
      </div>
    </Dialog>
  );
}
