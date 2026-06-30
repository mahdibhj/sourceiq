"use client";

import { useState } from "react";
import { SortableTh, sortRows, useTableSort } from "@/components/ui/table-sort";
import type { DsColumn } from "@/types/catalog";
import { ColumnDrawer } from "./column-drawer";

type SortKey = "name" | "data_type" | "description" | "null_percentage";

const SORT_ACCESSORS = {
  name: (c: DsColumn) => c.name,
  data_type: (c: DsColumn) => c.data_type,
  description: (c: DsColumn) => c.description,
  null_percentage: (c: DsColumn) => c.null_percentage,
};

export function ColumnsTable({
  tableId,
  columns,
  polling,
  onStartPolling,
}: {
  tableId: number;
  columns: DsColumn[];
  polling: boolean;
  onStartPolling: () => void;
}) {
  const [selectedColumnId, setSelectedColumnId] = useState<number | null>(null);
  const { sort, toggleSort } = useTableSort<SortKey>();
  // Derived fresh from `columns` (live query data) every render, rather than a
  // frozen snapshot — so polling after "Describe column" actually shows up here.
  const selectedColumn = columns.find((c) => c.id === selectedColumnId) ?? null;
  const sortedColumns = sortRows(columns, sort, SORT_ACCESSORS);

  return (
    <div className="space-y-2">
      <div className="overflow-x-auto rounded-lg border border-border">
        <table className="w-full text-sm">
          <thead className="bg-muted text-left text-muted-foreground">
            <tr>
              <SortableTh sortKey="name" sort={sort} onToggle={toggleSort} className="px-3 py-2 font-medium">
                Name
              </SortableTh>
              <SortableTh sortKey="data_type" sort={sort} onToggle={toggleSort} className="px-3 py-2 font-medium">
                Type
              </SortableTh>
              <SortableTh sortKey="description" sort={sort} onToggle={toggleSort} className="px-3 py-2 font-medium">
                Description
              </SortableTh>
              <SortableTh sortKey="null_percentage" sort={sort} onToggle={toggleSort} className="px-3 py-2 font-medium">
                Profiling
              </SortableTh>
            </tr>
          </thead>
          <tbody>
            {sortedColumns.map((column) => (
              <tr
                key={column.id}
                className="cursor-pointer border-t border-border hover:bg-muted"
                onClick={() => setSelectedColumnId(column.id)}
              >
                <td className="px-3 py-2 font-medium text-foreground">
                  {column.is_primary_key && <span className="mr-1 text-primary">🔑</span>}
                  {column.name}
                </td>
                <td className="px-3 py-2 text-muted-foreground">{column.data_type}</td>
                <td className="px-3 py-2 max-w-xs truncate text-muted-foreground">
                  {column.description || <span className="text-muted-foreground/60">—</span>}
                </td>
                <td className="px-3 py-2">
                  <ProfilingSparkline nullPercentage={column.null_percentage} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {selectedColumn && (
        <ColumnDrawer
          tableId={tableId}
          column={selectedColumn}
          onClose={() => setSelectedColumnId(null)}
          polling={polling}
          onStartPolling={onStartPolling}
        />
      )}
    </div>
  );
}

function ProfilingSparkline({ nullPercentage }: { nullPercentage: number | null }) {
  if (nullPercentage === null) return <span className="text-xs text-muted-foreground">Not profiled</span>;
  return (
    <div className="flex h-2 w-24 overflow-hidden rounded-full bg-success/20" title={`${nullPercentage}% null`}>
      <div className="h-full bg-error" style={{ width: `${Math.min(nullPercentage, 100)}%` }} />
    </div>
  );
}
