"use client";

import Image from "next/image";
import { useMemo, useState } from "react";
import { useQuickPreviewTable, useTable, useTables } from "@/hooks/useCatalog";
import { DB_TYPE_LOGOS } from "@/lib/logos";
import type { DsTableSummary } from "@/types/catalog";
import { QuickPreviewModal } from "./quick-preview-modal";

function groupBySchema(tables: DsTableSummary[]): { schemaName: string; tables: DsTableSummary[] }[] {
  const map = new Map<string, DsTableSummary[]>();
  for (const table of tables) {
    const list = map.get(table.schema_name);
    if (list) list.push(table);
    else map.set(table.schema_name, [table]);
  }
  return Array.from(map.entries()).map(([schemaName, schemaTables]) => ({ schemaName, tables: schemaTables }));
}

/** SQL Studio's object explorer — scoped to the active worksheet's own
 * datasource (not a multi-datasource picker: a query already only ever runs
 * against the one datasource it was created for). Double-click a table or
 * column to insert its name into the editor at the cursor; right-click a
 * table for a quick "Select top 100 rows" peek that doesn't touch the
 * worksheet's own query. */
export function StudioObjectTree({
  datasourceId,
  datasourceName,
  dbTypeCode,
  onInsert,
}: {
  datasourceId: number;
  datasourceName: string;
  dbTypeCode: string;
  onInsert: (text: string) => void;
}) {
  const { data: tables, isLoading } = useTables(datasourceId);
  const schemaGroups = useMemo(() => (tables ? groupBySchema(tables) : []), [tables]);

  return (
    <div className="flex h-full flex-col gap-2">
      <div className="flex items-center gap-2 px-1 py-1">
        {DB_TYPE_LOGOS[dbTypeCode] && (
          <Image
            src={DB_TYPE_LOGOS[dbTypeCode]}
            alt={dbTypeCode}
            width={16}
            height={16}
            className="h-4 w-4 shrink-0 object-contain"
          />
        )}
        <span className="truncate text-sm font-medium text-foreground">{datasourceName}</span>
      </div>
      <div className="modern-scrollbar flex-1 space-y-0.5 overflow-y-auto">
        {isLoading && <p className="px-1 text-xs text-muted-foreground">Loading…</p>}
        {!isLoading && schemaGroups.length === 0 && (
          <p className="px-1 text-xs text-muted-foreground">No tables introspected yet.</p>
        )}
        {schemaGroups.map((group) => (
          <SchemaNode
            key={group.schemaName}
            schemaName={group.schemaName}
            tables={group.tables}
            defaultExpanded={schemaGroups.length === 1}
            onInsert={onInsert}
          />
        ))}
      </div>
    </div>
  );
}

function SchemaNode({
  schemaName,
  tables,
  defaultExpanded,
  onInsert,
}: {
  schemaName: string;
  tables: DsTableSummary[];
  defaultExpanded: boolean;
  onInsert: (text: string) => void;
}) {
  const [expanded, setExpanded] = useState(defaultExpanded);

  return (
    <div>
      <button
        type="button"
        onClick={() => setExpanded((e) => !e)}
        aria-label={expanded ? "Collapse table list" : "Expand table list"}
        className="flex w-full items-center gap-1 rounded-md px-1 py-1 text-left text-sm text-foreground hover:bg-muted"
      >
        <span className="shrink-0 text-xs text-muted-foreground">{expanded ? "▾" : "▸"}</span>
        <span className="truncate font-medium">{schemaName}</span>
        <span className="ml-auto shrink-0 text-xs text-muted-foreground">{tables.length}</span>
      </button>
      {expanded && (
        <div className="ml-4 space-y-0.5">
          {tables.map((table) => (
            <TableNode key={table.id} table={table} onInsert={onInsert} />
          ))}
        </div>
      )}
    </div>
  );
}

function TableNode({ table, onInsert }: { table: DsTableSummary; onInsert: (text: string) => void }) {
  const [expanded, setExpanded] = useState(false);
  const [menuPos, setMenuPos] = useState<{ x: number; y: number } | null>(null);
  const [previewOpen, setPreviewOpen] = useState(false);
  const { data: fullTable } = useTable(expanded ? table.id : null);
  const quickPreview = useQuickPreviewTable();

  const qualifiedName = `${table.schema_name}.${table.table_name}`;

  const handleContextMenu = (e: React.MouseEvent) => {
    e.preventDefault();
    setMenuPos({ x: e.clientX, y: e.clientY });
  };

  const handleSelectTop100 = () => {
    setMenuPos(null);
    setPreviewOpen(true);
    quickPreview.mutate(table.id);
  };

  return (
    <div>
      <div className="flex items-center gap-1 rounded-md px-1 py-1 hover:bg-muted" onContextMenu={handleContextMenu}>
        <button
          type="button"
          onClick={() => setExpanded((e) => !e)}
          aria-label={expanded ? "Collapse columns" : "Expand columns"}
          className="shrink-0 px-0.5 text-xs text-muted-foreground hover:text-foreground"
        >
          {expanded ? "▾" : "▸"}
        </button>
        <span
          onDoubleClick={() => onInsert(qualifiedName)}
          title="Double-click to insert into the editor — right-click for more actions"
          className="min-w-0 flex-1 cursor-pointer truncate text-sm text-foreground select-none"
        >
          {table.table_name}
        </span>
      </div>

      {expanded && (
        <div className="ml-4 space-y-0.5">
          {!fullTable && <p className="px-1 text-xs text-muted-foreground">Loading columns…</p>}
          {fullTable?.columns.map((col) => (
            <div key={col.id} className="group relative">
              <div
                onDoubleClick={() => onInsert(col.name)}
                className="flex cursor-pointer items-center gap-1 rounded-md px-1 py-0.5 text-xs text-muted-foreground select-none hover:bg-muted hover:text-foreground"
              >
                <span className="min-w-0 flex-1 truncate">{col.name}</span>
                <span className="max-w-[40%] shrink-0 truncate text-[10px] opacity-70">{col.data_type}</span>
              </div>
              <div className="pointer-events-none absolute left-0 top-full z-30 mt-0.5 max-w-[220px] whitespace-nowrap rounded-md bg-foreground px-2 py-1 text-xs font-medium text-background opacity-0 shadow-lg transition-opacity group-hover:opacity-100">
                {col.data_type} · {col.is_nullable ? "nullable" : "not null"}
                {col.is_primary_key ? " · primary key" : ""}
              </div>
            </div>
          ))}
        </div>
      )}

      {menuPos && (
        <>
          <div className="fixed inset-0 z-40" onClick={() => setMenuPos(null)} />
          <div
            role="menu"
            className="fixed z-50 min-w-[180px] rounded-md border border-border bg-background py-1 shadow-lg"
            style={{ left: menuPos.x, top: menuPos.y }}
          >
            <button
              type="button"
              role="menuitem"
              onClick={handleSelectTop100}
              className="block w-full px-3 py-1.5 text-left text-xs text-foreground hover:bg-muted"
            >
              Select top 100 rows
            </button>
          </div>
        </>
      )}

      {previewOpen && (
        <QuickPreviewModal
          tableLabel={qualifiedName}
          sample={quickPreview.data ?? null}
          loading={quickPreview.isPending}
          error={quickPreview.error instanceof Error ? quickPreview.error.message : null}
          onClose={() => setPreviewOpen(false)}
        />
      )}
    </div>
  );
}
