"use client";

import { useState } from "react";
import { StatusPill } from "@/components/ui/status-pill";
import { useQueryExec, useQueryExecRelatedKnowledge } from "@/hooks/useSqldev";
import { cn } from "@/lib/utils/cn";
import type { DocInsightKind } from "@/types/knowledge";

const KIND_LABELS: Record<DocInsightKind, string> = {
  glossary: "Glossary",
  business_rule: "Business rule",
  join_rule: "Join rule",
  grain: "Grain",
  calculation: "Calculation",
  constraint: "Constraint",
  quality_caveat: "Quality caveat",
  naming_convention: "Naming",
  kpi_definition: "KPI",
  ingestion_rule: "Ingestion",
  other: "Other",
};

/**
 * The client-documentation insights the worksheet's next prompt will carry —
 * the same set the agent injects (`agent.documented_rules`), not a second
 * selection. Shown next to the relevant tables so a human can see which
 * documented rules are shaping the SQL instead of taking it on faith
 * (DATASOURCE_KNOWLEDGE.md).
 *
 * Scoped by the worksheet's relevant tables, so it moves with them: drop a
 * table from the context above and the rules that came with it leave here too.
 */
export function RelatedKnowledgePanel({ queryExecId }: { queryExecId: number }) {
  const { data: queryExec } = useQueryExec(queryExecId);
  const { data: insights, isLoading, error } = useQueryExecRelatedKnowledge(queryExecId, queryExec?.relevant_tables);
  const [expandedId, setExpandedId] = useState<number | null>(null);

  if (isLoading) return <p className="p-1 text-xs text-muted-foreground">Loading…</p>;
  if (error) {
    return (
      <p className="p-1 text-xs text-error">
        {error instanceof Error ? error.message : "Failed to load related knowledge."}
      </p>
    );
  }
  if (!insights || insights.length === 0) {
    return (
      <p className="rounded-lg border border-dashed border-border p-3 text-xs text-muted-foreground">
        {queryExec && queryExec.relevant_tables.length === 0
          ? "Pick some relevant tables above — documented rules are matched to them."
          : "No documented rules apply to these tables. Upload client documentation on the datasource to build this up."}
      </p>
    );
  }

  return (
    <div className="space-y-1">
      {insights.map((insight) => {
        const expanded = expandedId === insight.id;
        return (
          <div key={insight.id} className="rounded-md border border-border px-2 py-1.5">
            <button
              type="button"
              onClick={() => setExpandedId(expanded ? null : insight.id)}
              aria-expanded={expanded}
              className="flex w-full items-start gap-2 text-left"
            >
              <span className="min-w-0 flex-1">
                <span className={cn("block text-xs text-foreground", !expanded && "line-clamp-2")}>
                  {insight.statement}
                </span>
              </span>
              <StatusPill tone="neutral">{KIND_LABELS[insight.kind] ?? insight.kind}</StatusPill>
            </button>
            {expanded && (
              <div className="mt-1.5 space-y-1 border-t border-border pt-1.5">
                {/* Where the rule came from. An insight with no traceable
                    source is exactly the kind a reader should distrust, so
                    the provenance is part of the row, not a tooltip. */}
                <p className="text-[11px] text-muted-foreground">
                  {insight.document_title}
                  {insight.page_ref && ` · ${insight.page_ref}`}
                  {insight.table_name && ` · ${insight.table_name}`}
                  {insight.column_name && `.${insight.column_name}`}
                </p>
                {insight.evidence && (
                  <p className="border-l-2 border-border pl-2 text-[11px] italic text-muted-foreground">
                    &ldquo;{insight.evidence}&rdquo;
                  </p>
                )}
                {insight.status === "draft" && (
                  <p className="text-[11px] text-warning">
                    Unreviewed — this datasource allows draft insights into prompts.
                  </p>
                )}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}
