"use client";

import { useState } from "react";
import { BarChart } from "@/components/ui/bar-chart";
import { useDashboardBreakdown } from "@/hooks/useProjects";
import { cn } from "@/lib/utils/cn";
import type { DashboardTile, ProjectDashboardStats, TokenDimension } from "@/types/project";

const TILES: { tile: DashboardTile; label: string; hint?: string }[] = [
  { tile: "datasources", label: "Datasources" },
  { tile: "source_tables", label: "Source tables" },
  { tile: "profiled_tables", label: "Profiled tables" },
  { tile: "relations", label: "Relationships" },
  { tile: "insights", label: "Documented insights", hint: "Extracted from client documentation" },
  { tile: "approved_kpis", label: "Approved KPIs" },
  { tile: "final_queries", label: "Final SQL queries" },
  { tile: "tokens", label: "Tokens consumed" },
];

const TILE_VALUE: Record<DashboardTile, (stats: ProjectDashboardStats) => number | string> = {
  datasources: (s) => s.datasource_count,
  source_tables: (s) => s.source_table_count,
  profiled_tables: (s) => s.profiled_table_count,
  relations: (s) => s.relation_count,
  insights: (s) => s.insight_count,
  approved_kpis: (s) => s.approved_kpi_count,
  final_queries: (s) => s.final_query_count,
  tokens: (s) => formatMillions(s.total_tokens),
};

const CHART_TITLE: Record<DashboardTile, string> = {
  datasources: "Source tables per datasource",
  source_tables: "Source tables by documentation status",
  profiled_tables: "Profiled tables per datasource",
  relations: "Relationships by review status",
  insights: "Documented insights by kind",
  approved_kpis: "Approved KPIs by domain",
  final_queries: "Query execs by status",
  tokens: "Tokens consumed",
};

const TOKEN_DIMENSIONS: { value: TokenDimension; label: string }[] = [
  { value: "task", label: "By task" },
  { value: "provider", label: "By provider" },
  { value: "user", label: "By user" },
  { value: "status", label: "By status" },
];

function formatMillions(value: number): string {
  return `${(value / 1_000_000).toFixed(2)}M`;
}

export function DashboardStatTiles({ projectId, stats }: { projectId: number; stats: ProjectDashboardStats }) {
  // Newest first — a freshly clicked tile opens above the panels already on screen.
  const [openTiles, setOpenTiles] = useState<DashboardTile[]>([]);

  const toggle = (tile: DashboardTile) =>
    setOpenTiles((current) => (current.includes(tile) ? current.filter((t) => t !== tile) : [tile, ...current]));

  const hide = (tile: DashboardTile) => setOpenTiles((current) => current.filter((t) => t !== tile));

  return (
    <div className="space-y-3">
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4">
        {TILES.map(({ tile, label, hint }) => (
          <StatTileButton
            key={tile}
            label={label}
            value={TILE_VALUE[tile](stats)}
            hint={hint}
            active={openTiles.includes(tile)}
            onClick={() => toggle(tile)}
          />
        ))}
      </div>
      {openTiles.map((tile) => (
        <DashboardBreakdownPanel
          key={tile}
          projectId={projectId}
          tile={tile}
          title={CHART_TITLE[tile]}
          onHide={() => hide(tile)}
        />
      ))}
    </div>
  );
}

function StatTileButton({
  label,
  value,
  hint,
  active,
  onClick,
}: {
  label: string;
  value: number | string;
  hint?: string;
  active: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={active}
      className={cn(
        "rounded-lg border p-3 text-left transition-colors hover:border-primary",
        active ? "border-primary bg-primary/5" : "border-border"
      )}
    >
      <p className="text-xs text-muted-foreground">{label}</p>
      <p className="text-lg font-semibold text-foreground">{value}</p>
      {hint && <p className="mt-0.5 text-[11px] text-muted-foreground">{hint}</p>}
    </button>
  );
}

function DashboardBreakdownPanel({
  projectId,
  tile,
  title,
  onHide,
}: {
  projectId: number;
  tile: DashboardTile;
  title: string;
  onHide: () => void;
}) {
  const [dimension, setDimension] = useState<TokenDimension>("task");
  const { data, isLoading, error } = useDashboardBreakdown(projectId, tile, tile === "tokens" ? dimension : undefined);

  const hasData = (data?.items.length ?? 0) > 0 && data!.items.some((item) => item.value > 0);

  return (
    <div className="rounded-lg border border-border p-4">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-sm font-medium text-foreground">{title}</h2>
        <div className="flex items-center gap-2">
          {tile === "tokens" && (
            <div className="flex gap-1 rounded-lg bg-muted/40 p-1">
              {TOKEN_DIMENSIONS.map((d) => (
                <button
                  key={d.value}
                  type="button"
                  onClick={() => setDimension(d.value)}
                  className={cn(
                    "rounded-md px-2 py-1 text-xs font-medium transition-colors",
                    dimension === d.value
                      ? "bg-background text-foreground shadow-sm"
                      : "text-muted-foreground hover:text-foreground"
                  )}
                >
                  {d.label}
                </button>
              ))}
            </div>
          )}
          <button
            type="button"
            onClick={onHide}
            className="rounded-md px-1.5 py-0.5 text-sm leading-none text-muted-foreground hover:bg-muted hover:text-foreground"
            aria-label={`Hide ${title}`}
          >
            −
          </button>
        </div>
      </div>

      {isLoading ? (
        <p className="text-sm text-muted-foreground">Loading…</p>
      ) : error || !data ? (
        <p className="text-sm text-error">{error instanceof Error ? error.message : "Failed to load breakdown."}</p>
      ) : !hasData ? (
        <p className="text-sm text-muted-foreground">No data yet.</p>
      ) : (
        <BarChart items={data.items} valueFormatter={tile === "tokens" ? (v) => v.toLocaleString() : undefined} />
      )}
    </div>
  );
}
