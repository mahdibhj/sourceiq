"use client";

import Link from "next/link";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/select";
import { StatusPill } from "@/components/ui/status-pill";
import { SortableTh, sortRows, useTableSort } from "@/components/ui/table-sort";
import { useDatasources } from "@/hooks/useCatalog";
import { useProjectRelations, useSetRelationValidated } from "@/hooks/useRelationships";
import type { RelationSource, RelationType, RelationshipRole } from "@/types/catalog";
import type { ProjectRelation, RelationReviewFilter } from "@/types/relationships";

const TYPE_LABELS: Record<RelationType, string> = {
  one_to_many: "One to many",
  many_to_one: "Many to one",
  one_to_one: "One to one",
  many_to_many: "Many to many",
};

const ROLE_LABELS: Record<RelationshipRole, string> = {
  fact_to_dimension: "Fact to dimension",
  dimension_hierarchy: "Dimension hierarchy",
  lookup: "Lookup",
  self_referencing: "Self referencing",
  unknown: "Unknown",
};

const SOURCE_LABELS: Record<RelationSource, string> = {
  generated: "Generated",
  manual: "Manual",
  imported: "Imported",
};

type SortKey = "from" | "to" | "relation_type" | "relationship_role" | "confidence" | "source" | "is_validated";

// From/To sort by the qualified pair, so every relation of one table groups together.
const SORT_ACCESSORS = {
  from: (r: ProjectRelation) => `${r.from_datasource_name}.${r.from_table_name}.${r.from_column_name}`,
  to: (r: ProjectRelation) => `${r.to_datasource_name}.${r.to_table_name}.${r.to_column_name}`,
  relation_type: (r: ProjectRelation) => r.relation_type,
  relationship_role: (r: ProjectRelation) => r.relationship_role,
  confidence: (r: ProjectRelation) => (r.confidence === null ? null : Number(r.confidence)),
  source: (r: ProjectRelation) => r.source,
  is_validated: (r: ProjectRelation) => r.is_validated,
};

/** DRF serialises the DecimalField as a string ("0.850"); tolerate both. */
function formatConfidence(confidence: ProjectRelation["confidence"]): string {
  if (confidence === null || confidence === undefined) return "—";
  const value = Number(confidence);
  return Number.isFinite(value) ? `${Math.round(value * 100)}%` : "—";
}

export function RelationshipsExplorer({
  orgSlug,
  projectId,
  canEdit,
}: {
  orgSlug: string;
  projectId: number;
  /** `catalog: edit`, resolved server-side — without it the toggle is absent. */
  canEdit: boolean;
}) {
  const [datasourceId, setDatasourceId] = useState<number | null>(null);
  const [review, setReview] = useState<RelationReviewFilter>("all");
  const [source, setSource] = useState<RelationSource | null>(null);
  const { data: datasources } = useDatasources(projectId);
  const { data: relations, isLoading, error } = useProjectRelations(projectId, { datasourceId, review, source });
  const setValidated = useSetRelationValidated(projectId);
  const [actionError, setActionError] = useState<string | null>(null);
  const { sort, toggleSort } = useTableSort<SortKey>();
  const catalogBase = `/orgs/${orgSlug}/projects/${projectId}/catalog`;

  const handleToggle = async (relation: ProjectRelation) => {
    setActionError(null);
    try {
      await setValidated.mutateAsync({ relationId: relation.id, isValidated: !relation.is_validated });
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "Failed to update the relationship.");
    }
  };

  const validatedCount = relations?.filter((r) => r.is_validated).length ?? 0;

  return (
    <div className="flex-1 space-y-4 overflow-y-auto p-4">
      <div>
        <h1 className="text-lg font-semibold text-foreground">Relationships</h1>
        <p className="text-sm text-muted-foreground">
          Every relationship detected, declared or imported across this project&apos;s data sources.
          {relations && relations.length > 0 && ` ${validatedCount} of ${relations.length} validated.`}
        </p>
      </div>

      <div className="flex flex-wrap items-end gap-3">
        <FilterField label="Data source" htmlFor="relations-datasource">
          <Select
            id="relations-datasource"
            value={datasourceId ?? ""}
            onChange={(e) => setDatasourceId(e.target.value ? Number(e.target.value) : null)}
          >
            <option value="">All data sources</option>
            {datasources?.map((datasource) => (
              <option key={datasource.id} value={datasource.id}>
                {datasource.name}
              </option>
            ))}
          </Select>
        </FilterField>
        <FilterField label="Review state" htmlFor="relations-review">
          <Select
            id="relations-review"
            value={review}
            onChange={(e) => setReview(e.target.value as RelationReviewFilter)}
          >
            <option value="all">All</option>
            <option value="validated">Validated</option>
            <option value="to_review">To review</option>
          </Select>
        </FilterField>
        <FilterField label="Source" htmlFor="relations-source">
          <Select
            id="relations-source"
            value={source ?? ""}
            onChange={(e) => setSource(e.target.value ? (e.target.value as RelationSource) : null)}
          >
            <option value="">All sources</option>
            {(Object.keys(SOURCE_LABELS) as RelationSource[]).map((value) => (
              <option key={value} value={value}>
                {SOURCE_LABELS[value]}
              </option>
            ))}
          </Select>
        </FilterField>
      </div>

      {actionError && (
        <div role="alert" className="rounded-lg border border-error/30 bg-error/10 px-3 py-2 text-sm text-error">
          {actionError}
        </div>
      )}

      {isLoading ? (
        <p className="text-sm text-muted-foreground">Loading…</p>
      ) : error || !relations ? (
        <p className="text-sm text-error">{error instanceof Error ? error.message : "Failed to load relationships."}</p>
      ) : relations.length === 0 ? (
        <div className="space-y-2 rounded-lg border border-dashed border-border p-6 text-center">
          <p className="text-sm text-muted-foreground">
            {datasourceId !== null || review !== "all" || source !== null
              ? "No relationship matches these filters."
              : "No relationship detected or declared yet. Relationships are detected when tables are introspected, and can be added or imported per table in Schema Explorer."}
          </p>
          <Link href={catalogBase} className="text-sm font-medium text-primary hover:underline">
            Open Schema Explorer
          </Link>
        </div>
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
                {canEdit && <th className="px-3 py-2 font-medium">Review</th>}
              </tr>
            </thead>
            <tbody>
              {sortRows(relations, sort, SORT_ACCESSORS).map((relation) => (
                <tr key={relation.id} className="border-t border-border">
                  <td className="px-3 py-2">
                    <RelationEnd
                      datasource={relation.from_datasource_name}
                      table={relation.from_table_name}
                      tableId={relation.from_table_id}
                      column={relation.from_column_name}
                      catalogBase={catalogBase}
                    />
                  </td>
                  <td className="px-3 py-2">
                    <RelationEnd
                      datasource={relation.to_datasource_name}
                      table={relation.to_table_name}
                      tableId={relation.to_table_id}
                      column={relation.to_column_name}
                      catalogBase={catalogBase}
                    />
                  </td>
                  <td className="px-3 py-2 text-muted-foreground">
                    {TYPE_LABELS[relation.relation_type] ?? relation.relation_type}
                  </td>
                  <td className="px-3 py-2 text-muted-foreground">
                    {ROLE_LABELS[relation.relationship_role] ?? relation.relationship_role}
                  </td>
                  <td className="px-3 py-2 text-muted-foreground">{formatConfidence(relation.confidence)}</td>
                  <td className="px-3 py-2">
                    <StatusPill tone="neutral">{SOURCE_LABELS[relation.source] ?? relation.source}</StatusPill>
                  </td>
                  <td className="px-3 py-2">
                    {relation.is_validated ? (
                      <StatusPill tone="success">Validated</StatusPill>
                    ) : (
                      <StatusPill tone="warning">To review</StatusPill>
                    )}
                  </td>
                  {canEdit && (
                    <td className="px-3 py-2">
                      <Button
                        variant="secondary"
                        className="px-2.5 py-1 text-xs"
                        onClick={() => handleToggle(relation)}
                        disabled={setValidated.isPending}
                        aria-label={`${relation.is_validated ? "Unvalidate" : "Validate"} ${relation.from_table_name}.${relation.from_column_name} → ${relation.to_table_name}.${relation.to_column_name}`}
                      >
                        {relation.is_validated ? "Unvalidate" : "Validate"}
                      </Button>
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function RelationEnd({
  datasource,
  table,
  tableId,
  column,
  catalogBase,
}: {
  datasource: string;
  table: string;
  tableId: number;
  column: string;
  catalogBase: string;
}) {
  return (
    <div className="min-w-0">
      <div className="text-xs text-muted-foreground">{datasource}</div>
      <Link
        href={`${catalogBase}?openTable=${tableId}`}
        className="font-mono text-xs text-foreground hover:text-primary hover:underline"
      >
        {table}
      </Link>
      <span className="font-mono text-xs text-muted-foreground">.{column}</span>
    </div>
  );
}

function FilterField({ label, htmlFor, children }: { label: string; htmlFor: string; children: React.ReactNode }) {
  return (
    <div className="w-48 space-y-1">
      <label htmlFor={htmlFor} className="text-xs font-medium text-muted-foreground">
        {label}
      </label>
      {children}
    </div>
  );
}
