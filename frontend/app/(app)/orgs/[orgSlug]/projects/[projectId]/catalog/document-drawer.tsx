"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Drawer } from "@/components/ui/drawer";
import { StatusPill } from "@/components/ui/status-pill";
import { useDocumentInsights, useUpdateInsight } from "@/hooks/useKnowledge";
import type { DocInsight, DocInsightKind } from "@/types/knowledge";

const KIND_LABELS: Record<DocInsightKind, string> = {
  glossary: "Glossary",
  business_rule: "Business rule",
  join_rule: "Join rule",
  grain: "Grain",
  calculation: "Calculation",
  constraint: "Constraint",
  quality_caveat: "Quality caveat",
  naming_convention: "Naming convention",
  kpi_definition: "KPI definition",
  ingestion_rule: "Ingestion rule",
  other: "Other",
};

function InsightCard({
  insight,
  documentId,
  datasourceId,
}: {
  insight: DocInsight;
  documentId: number;
  datasourceId: number;
}) {
  const update = useUpdateInsight(documentId, datasourceId);
  const [editing, setEditing] = useState(false);
  const [statement, setStatement] = useState(insight.statement);

  const target = insight.column_name
    ? `${insight.table_name}.${insight.column_name}`
    : insight.table_name || null;

  return (
    <div className="rounded border border-border p-3">
      <div className="flex items-start justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="rounded bg-muted px-1.5 py-0.5 text-[11px] text-muted-foreground">
            {KIND_LABELS[insight.kind] ?? insight.kind}
          </span>
          {target ? <span className="font-mono text-xs">{target}</span> : null}
          {/* A proposed target that didn't resolve is shown, not hidden: it
              usually means the doc describes a table nobody introspected yet. */}
          {!target && insight.proposed_target ? (
            <span className="text-xs text-warning">target not recognised: {insight.proposed_target}</span>
          ) : null}
          <StatusPill
            tone={
              insight.status === "accepted" ? "success" : insight.status === "rejected" ? "neutral" : "warning"
            }
          >
            {insight.status}
          </StatusPill>
        </div>
        <span className="shrink-0 text-xs text-muted-foreground">
          {Math.round(insight.confidence * 100)}%
        </span>
      </div>

      {editing ? (
        <textarea
          className="mt-2 h-20 w-full rounded border border-border bg-background p-2 text-sm"
          value={statement}
          onChange={(e) => setStatement(e.target.value)}
        />
      ) : (
        <p className="mt-2 text-sm">{insight.statement}</p>
      )}

      {insight.evidence ? (
        <p className="mt-1 border-l-2 border-border pl-2 text-xs italic text-muted-foreground">
          « {insight.evidence} »{insight.page_ref ? ` — ${insight.page_ref}` : ""}
        </p>
      ) : null}

      <div className="mt-2 flex gap-2">
        {editing ? (
          <>
            <Button
              onClick={() => {
                update.mutate({ insightId: insight.id, statement });
                setEditing(false);
              }}
            >
              Save
            </Button>
            <Button
              variant="ghost"
              onClick={() => {
                setStatement(insight.statement);
                setEditing(false);
              }}
            >
              Cancel
            </Button>
          </>
        ) : (
          <>
            <Button
              variant="secondary"
              disabled={insight.status === "accepted" || update.isPending}
              onClick={() => update.mutate({ insightId: insight.id, status: "accepted" })}
            >
              Accept
            </Button>
            <Button variant="ghost" onClick={() => setEditing(true)}>
              Edit
            </Button>
            <Button
              variant="ghost"
              disabled={insight.status === "rejected" || update.isPending}
              onClick={() => update.mutate({ insightId: insight.id, status: "rejected" })}
            >
              Reject
            </Button>
          </>
        )}
      </div>
    </div>
  );
}

export function DocumentDrawer({
  documentId,
  datasourceId,
  onClose,
}: {
  documentId: number | null;
  datasourceId: number;
  onClose: () => void;
}) {
  const { data: insights, isLoading } = useDocumentInsights(documentId);

  const grouped = (insights ?? []).reduce<Record<string, DocInsight[]>>((acc, insight) => {
    const key = insight.column_name
      ? `${insight.table_name}.${insight.column_name}`
      : insight.table_name || "Whole datasource";
    (acc[key] ||= []).push(insight);
    return acc;
  }, {});

  return (
    <Drawer open={documentId !== null} onOpenChange={(open) => !open && onClose()} title="Document insights">
      {isLoading ? (
        <p className="text-sm text-muted-foreground">Loading…</p>
      ) : insights && insights.length > 0 ? (
        <div className="space-y-5">
          {Object.entries(grouped).map(([target, items]) => (
            <div key={target} className="space-y-2">
              <h4 className="font-mono text-xs uppercase text-muted-foreground">{target}</h4>
              {items.map((insight) => (
                <InsightCard
                  key={insight.id}
                  insight={insight}
                  documentId={documentId as number}
                  datasourceId={datasourceId}
                />
              ))}
            </div>
          ))}
        </div>
      ) : (
        <p className="text-sm text-muted-foreground">
          No insights extracted from this document. That can be a legitimate result — a commercial contract
          holds nothing a data engineer needs.
        </p>
      )}
    </Drawer>
  );
}
