import { useState } from "react";
import { Button } from "@/components/ui/button";
import type { PreviewSample, SourceSample } from "@/types/sqldev";

const COLLAPSED_ROW_COUNT = 10;

/** Read-only, virtualized in the original spec — kept as a plain scrollable
 * table here (same simplification already made for the settings-file viewer
 * and every other "grid" surface in this codebase; no virtualization library
 * is in use anywhere yet). Capped at 1000 rows server-side (SQL_DEV.md §4).
 * Collapsed to a short preview by default — "Show more" reveals the rest,
 * up to that same 1000-row server cap. */
export function ResultGrid({ sample }: { sample: PreviewSample }) {
  const [expanded, setExpanded] = useState(false);
  const rows = expanded ? sample.rows : sample.rows.slice(0, COLLAPSED_ROW_COUNT);
  const hiddenCount = sample.rows.length - rows.length;

  return (
    <div className="space-y-2">
      {sample.source_sample && <SampleBanner source={sample.source_sample} />}
      <div className="modern-scrollbar overflow-auto rounded-lg border border-border">
        <table className="w-full text-left text-xs">
          <thead className="sticky top-0 bg-muted/40">
            <tr>
              {sample.columns.map((col) => (
                <th key={col} className="whitespace-nowrap px-3 py-2 font-medium text-foreground">
                  {col}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, i) => (
              <tr key={i} className="border-t border-border">
                {row.map((value, j) => (
                  <td key={j} className="whitespace-nowrap px-3 py-1.5 text-muted-foreground">
                    {value === null ? <span className="italic">null</span> : String(value)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
        <div className="flex items-center justify-between border-t border-border px-3 py-1.5 text-xs text-muted-foreground">
          <span>
            {sample.row_count} row{sample.row_count === 1 ? "" : "s"}
            {sample.truncated && " · truncated at 1000 rows"}
          </span>
          {hiddenCount > 0 && (
            <Button variant="secondary" className="px-2 py-1 text-xs" onClick={() => setExpanded(true)}>
              Show more ({hiddenCount} more)
            </Button>
          )}
          {expanded && sample.rows.length > COLLAPSED_ROW_COUNT && (
            <Button variant="secondary" className="px-2 py-1 text-xs" onClick={() => setExpanded(false)}>
              Show less
            </Button>
          )}
        </div>
      </div>
    </div>
  );
}

/** A query on an API datasource ran on the records the preview fetched, not on
 * the whole API: filters and aggregates cover that sample. Said above the
 * result, not buried in a tooltip (API_DATASOURCES.md). */
function SampleBanner({ source }: { source: SourceSample }) {
  const tables = Object.entries(source.tables);
  const partial = tables.filter(([, t]) => !t.complete);
  const dropped = tables.reduce((sum, [, t]) => sum + (t.values_dropped ?? 0), 0);
  if (partial.length === 0 && dropped === 0) return null;
  return (
    <div role="status" className="rounded-lg border border-warning/30 bg-warning/10 px-3 py-2 text-xs text-foreground">
      {partial.length > 0 && (
        <p>
          Computed on a sample of the API&apos;s records, not all of them —{" "}
          {partial.map(([name, t]) => `${name}: ${t.records.toLocaleString()} records`).join(", ")}. Filters and
          aggregates only cover that sample; narrow it with the endpoint&apos;s fixed query parameters if needed.
        </p>
      )}
      {dropped > 0 && (
        <p>
          {dropped.toLocaleString()} value{dropped === 1 ? "" : "s"} didn&apos;t fit {dropped === 1 ? "its" : "their"}{" "}
          column&apos;s type and show as null.
        </p>
      )}
    </div>
  );
}
