"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { StatusPill } from "@/components/ui/status-pill";
import { useTable, useTables } from "@/hooks/useCatalog";
import {
  useCreateQualityRule,
  useDeleteQualityRule,
  useQualityChecks,
  useRunDatasourceQualityChecks,
  useRunQualityRule,
  useUpdateQualityRule,
} from "@/hooks/useQuality";
import type { DataSource } from "@/types/datasource";
import type {
  IntegrityCheckRow,
  QualityCheckResult,
  QualityRule,
  QualityRuleParams,
  QualityRuleType,
  QualitySeverity,
} from "@/types/quality";

export const RULE_TYPE_LABELS: Record<QualityRuleType, string> = {
  not_null: "Not null",
  unique: "Unique",
  accepted_values: "Accepted values",
  range: "Range",
  regex: "Regular expression",
  like: "LIKE pattern",
  row_count_min: "Minimum row count",
  custom_sql: "Custom SQL",
};

const TABLE_LEVEL_TYPES: QualityRuleType[] = ["row_count_min", "custom_sql"];
const SEVERITY_TONE = { info: "info", warning: "warning", error: "error" } as const;
const STATUS_TONE = { passed: "success", failed: "error", error: "warning" } as const;
/** After "Run all", poll the results this long — the checks run in a worker. */
const POLL_AFTER_RUN_MS = 60_000;

export function isTableLevel(ruleType: QualityRuleType): boolean {
  return TABLE_LEVEL_TYPES.includes(ruleType);
}

/** One-line description of what a rule expects — shown in the list. */
export function describeRule(rule: Pick<QualityRule, "rule_type" | "params">): string {
  const p = rule.params;
  switch (rule.rule_type) {
    case "accepted_values":
      return `in (${(p.values ?? []).join(", ")})`;
    case "range": {
      const parts = [];
      if (p.min !== null && p.min !== undefined) parts.push(`≥ ${p.min}`);
      if (p.max !== null && p.max !== undefined) parts.push(`≤ ${p.max}`);
      return parts.join(" and ");
    }
    case "regex":
      return `matches ${p.pattern ?? ""}`;
    case "like":
      return `LIKE ${p.pattern ?? ""}`;
    case "row_count_min":
      return `at least ${p.min_rows ?? 0} rows`;
    case "custom_sql":
      return p.sql ?? "";
    default:
      return "";
  }
}

/** "12" stays a number for a numeric comparison; anything else is a string
 * the database coerces to the column's type (a date, a code). */
function parseBound(raw: string): string | number | null {
  const trimmed = raw.trim();
  if (trimmed === "") return null;
  return /^-?\d+(\.\d+)?$/.test(trimmed) ? Number(trimmed) : trimmed;
}

export function QualityChecksPanel({
  projectId,
  catalogBase,
  datasources,
  selectedDatasourceIds,
  canEdit,
  canRun,
}: {
  projectId: number;
  catalogBase: string;
  datasources: DataSource[];
  selectedDatasourceIds: number[];
  canEdit: boolean;
  canRun: boolean;
}) {
  const [pollUntil, setPollUntil] = useState<number | null>(null);
  const { data, isLoading, error } = useQualityChecks(projectId, selectedDatasourceIds, {
    refetchInterval: pollUntil !== null ? 3000 : false,
  });
  const runAll = useRunDatasourceQualityChecks(projectId);
  const [notice, setNotice] = useState<string | null>(null);
  const [dialogRule, setDialogRule] = useState<QualityRule | "new" | null>(null);

  useEffect(() => {
    if (pollUntil === null) return;
    const timer = setTimeout(() => setPollUntil(null), Math.max(pollUntil - Date.now(), 0));
    return () => clearTimeout(timer);
  }, [pollUntil]);

  const scoped =
    selectedDatasourceIds.length === 0
      ? datasources
      : datasources.filter((datasource) => selectedDatasourceIds.includes(datasource.id));

  const onRunAll = (datasource: DataSource) => {
    setNotice(null);
    runAll.mutate(datasource.id, {
      onSuccess: () => {
        setNotice(`Checks queued for ${datasource.name} — results appear below as they complete.`);
        setPollUntil(Date.now() + POLL_AFTER_RUN_MS);
      },
      onError: (err) => setNotice(err instanceof Error ? err.message : "Failed to start the checks."),
    });
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-5">
        <div>
          <h2 className="text-base font-semibold text-foreground">Rules &amp; integrity checks</h2>
          <p className="text-xs text-muted-foreground">
            Unlike the findings above, these run one bounded, read-only COUNT query against the source.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {canRun &&
            scoped.map((datasource) => (
              <Button
                key={datasource.id}
                variant="secondary"
                className="px-3 py-1.5 text-xs"
                disabled={runAll.isPending}
                onClick={() => onRunAll(datasource)}
              >
                Run all checks · {datasource.name}
              </Button>
            ))}
          {canEdit && (
            <Button className="px-3 py-1.5 text-xs" onClick={() => setDialogRule("new")}>
              New rule
            </Button>
          )}
        </div>
      </div>
      {notice && (
        <p role="status" className="text-xs text-muted-foreground">
          {notice}
        </p>
      )}

      {isLoading ? (
        <p className="text-sm text-muted-foreground">Loading checks…</p>
      ) : error || !data ? (
        <p className="text-sm text-error">{error instanceof Error ? error.message : "Failed to load quality checks."}</p>
      ) : (
        <>
          <RulesSection
            projectId={projectId}
            rules={data.rules}
            catalogBase={catalogBase}
            canEdit={canEdit}
            canRun={canRun}
            onEdit={(rule) => setDialogRule(rule)}
          />
          <IntegritySection rows={data.relations} catalogBase={catalogBase} />
        </>
      )}

      {dialogRule !== null && (
        <RuleDialog
          projectId={projectId}
          datasources={scoped.length > 0 ? scoped : datasources}
          rule={dialogRule === "new" ? null : dialogRule}
          onClose={() => setDialogRule(null)}
        />
      )}
    </div>
  );
}

function ResultCells({ result, emptyLabel }: { result: QualityCheckResult | null; emptyLabel: string }) {
  if (!result) {
    return (
      <>
        <td className="px-3 py-2">
          <StatusPill>{emptyLabel}</StatusPill>
        </td>
        <td className="px-3 py-2 text-muted-foreground">—</td>
      </>
    );
  }
  return (
    <>
      <td className="px-3 py-2 align-top">
        <StatusPill tone={STATUS_TONE[result.status]}>{result.status}</StatusPill>
        <p className="mt-0.5 text-[11px] text-muted-foreground">{new Date(result.checked_at).toLocaleString()}</p>
      </td>
      <td className="px-3 py-2 align-top">
        {result.status === "error" ? (
          <p className="max-w-xs break-words text-xs text-error">{result.error_message}</p>
        ) : (
          <>
            <span className="text-foreground">{(result.violating_count ?? 0).toLocaleString()}</span>
            {result.observed_value !== null && (
              <span className="ml-1 text-xs text-muted-foreground">
                ({result.observed_value.toLocaleString()} rows)
              </span>
            )}
            {result.sample_values.length > 0 && (
              <p className="mt-0.5 max-w-xs truncate font-mono text-[11px] text-muted-foreground">
                e.g. {result.sample_values.map((value) => String(value)).join(", ")}
              </p>
            )}
          </>
        )}
      </td>
    </>
  );
}

function RulesSection({
  projectId,
  rules,
  catalogBase,
  canEdit,
  canRun,
  onEdit,
}: {
  projectId: number;
  rules: QualityRule[];
  catalogBase: string;
  canEdit: boolean;
  canRun: boolean;
  onEdit: (rule: QualityRule) => void;
}) {
  const update = useUpdateQualityRule(projectId);
  const remove = useDeleteQualityRule(projectId);
  const run = useRunQualityRule(projectId);
  const [actionError, setActionError] = useState<string | null>(null);
  const onError = (err: unknown) => setActionError(err instanceof Error ? err.message : "Action failed.");

  return (
    <section aria-labelledby="quality-rules" className="space-y-2">
      <div>
        <h3 id="quality-rules" className="text-sm font-semibold text-foreground">
          Rules <span className="font-normal text-muted-foreground">({rules.length})</span>
        </h3>
        <p className="text-xs text-muted-foreground">
          Expectations you declare on a column or a table, checked against the live source.
        </p>
      </div>
      {actionError && <p className="text-xs text-error">{actionError}</p>}
      {rules.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          No rule yet.{canEdit ? " Use “New rule” to declare one." : ""}
        </p>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-border">
          <table className="w-full text-sm">
            <thead className="bg-muted text-left text-muted-foreground">
              <tr>
                <th className="px-3 py-2 font-medium">Rule</th>
                <th className="px-3 py-2 font-medium">Target</th>
                <th className="px-3 py-2 font-medium">Severity</th>
                <th className="px-3 py-2 font-medium">Status</th>
                <th className="px-3 py-2 font-medium">Violations</th>
                <th className="px-3 py-2 font-medium">Enabled</th>
                {(canEdit || canRun) && <th className="px-3 py-2 font-medium">Actions</th>}
              </tr>
            </thead>
            <tbody>
              {rules.map((rule) => (
                <tr key={rule.id} className="border-t border-border">
                  <td className="px-3 py-2 align-top">
                    <p className="font-medium text-foreground">{RULE_TYPE_LABELS[rule.rule_type]}</p>
                    <p className="max-w-xs truncate font-mono text-[11px] text-muted-foreground">{describeRule(rule)}</p>
                    {rule.description && <p className="text-xs text-muted-foreground">{rule.description}</p>}
                  </td>
                  <td className="px-3 py-2 align-top">
                    <p className="text-xs text-muted-foreground">{rule.datasource_name}</p>
                    <Link
                      href={`${catalogBase}?openTable=${rule.ds_table}`}
                      className="font-mono text-xs text-foreground hover:text-primary hover:underline"
                    >
                      {rule.table_name}
                    </Link>
                    {rule.column_name && <span className="font-mono text-xs text-foreground">.{rule.column_name}</span>}
                  </td>
                  <td className="px-3 py-2 align-top">
                    <StatusPill tone={SEVERITY_TONE[rule.severity]}>{rule.severity}</StatusPill>
                  </td>
                  <ResultCells result={rule.latest_result} emptyLabel="Never run" />
                  <td className="px-3 py-2 align-top">
                    <Checkbox
                      aria-label={`Enable rule ${rule.id}`}
                      checked={rule.is_enabled}
                      disabled={!canEdit || update.isPending}
                      onChange={(event) =>
                        update.mutate(
                          { ruleId: rule.id, input: { is_enabled: event.target.checked } },
                          { onError }
                        )
                      }
                    />
                  </td>
                  {(canEdit || canRun) && (
                    <td className="px-3 py-2 align-top">
                      <div className="flex flex-wrap gap-1">
                        {canRun && (
                          <Button
                            variant="secondary"
                            className="px-2 py-1 text-xs"
                            disabled={run.isPending && run.variables === rule.id}
                            onClick={() => {
                              setActionError(null);
                              run.mutate(rule.id, { onError });
                            }}
                          >
                            {run.isPending && run.variables === rule.id ? "Running…" : "Run"}
                          </Button>
                        )}
                        {canEdit && (
                          <>
                            <Button variant="ghost" className="px-2 py-1 text-xs" onClick={() => onEdit(rule)}>
                              Edit
                            </Button>
                            <Button
                              variant="ghost"
                              className="px-2 py-1 text-xs text-error"
                              disabled={remove.isPending}
                              onClick={() => {
                                if (window.confirm("Delete this rule and its results?")) {
                                  remove.mutate(rule.id, { onError });
                                }
                              }}
                            >
                              Delete
                            </Button>
                          </>
                        )}
                      </div>
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function IntegritySection({ rows, catalogBase }: { rows: IntegrityCheckRow[]; catalogBase: string }) {
  return (
    <section aria-labelledby="quality-integrity" className="space-y-2">
      <div>
        <h3 id="quality-integrity" className="text-sm font-semibold text-foreground">
          Referential integrity <span className="font-normal text-muted-foreground">({rows.length})</span>
        </h3>
        <p className="text-xs text-muted-foreground">
          For each relation, the child values with no matching parent row (orphans). Checked by “Run all checks”;
          relations across two data sources can’t be checked.
        </p>
      </div>
      {rows.length === 0 ? (
        <p className="text-sm text-muted-foreground">No relation detected or declared yet.</p>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-border">
          <table className="w-full text-sm">
            <thead className="bg-muted text-left text-muted-foreground">
              <tr>
                <th className="px-3 py-2 font-medium">Child column</th>
                <th className="px-3 py-2 font-medium">Parent column</th>
                <th className="px-3 py-2 font-medium">Status</th>
                <th className="px-3 py-2 font-medium">Orphans</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.relation_id} className="border-t border-border">
                  {[row.child, row.parent].map((side, index) => (
                    <td key={index} className="px-3 py-2 align-top">
                      <p className="text-xs text-muted-foreground">{side.datasource}</p>
                      <Link
                        href={`${catalogBase}?openTable=${side.table_id}`}
                        className="font-mono text-xs text-foreground hover:text-primary hover:underline"
                      >
                        {side.table}
                      </Link>
                      <span className="font-mono text-xs text-foreground">.{side.column}</span>
                    </td>
                  ))}
                  {row.checkable ? (
                    <ResultCells result={row.latest_result} emptyLabel="Not checked yet" />
                  ) : (
                    <>
                      <td className="px-3 py-2 align-top">
                        <StatusPill>Not checkable</StatusPill>
                      </td>
                      <td className="px-3 py-2 align-top text-xs text-muted-foreground">{row.not_checkable_reason}</td>
                    </>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

const ALL_TYPES = Object.keys(RULE_TYPE_LABELS) as QualityRuleType[];

export function RuleDialog({
  projectId,
  datasources,
  rule,
  onClose,
}: {
  projectId: number;
  datasources: DataSource[];
  /** null creates a new rule. */
  rule: QualityRule | null;
  onClose: () => void;
}) {
  const editing = rule !== null;
  const create = useCreateQualityRule(projectId);
  const update = useUpdateQualityRule(projectId);
  const [datasourceId, setDatasourceId] = useState<number | null>(rule?.datasource_id ?? datasources[0]?.id ?? null);
  const [tableId, setTableId] = useState<number | null>(rule?.ds_table ?? null);
  const [columnId, setColumnId] = useState<number | null>(rule?.column ?? null);
  const [ruleType, setRuleType] = useState<QualityRuleType>(rule?.rule_type ?? "not_null");
  const [severity, setSeverity] = useState<QualitySeverity>(rule?.severity ?? "warning");
  const [isEnabled, setIsEnabled] = useState(rule?.is_enabled ?? true);
  const [description, setDescription] = useState(rule?.description ?? "");
  const [values, setValues] = useState((rule?.params.values ?? []).join("\n"));
  const [min, setMin] = useState(rule?.params.min?.toString() ?? "");
  const [max, setMax] = useState(rule?.params.max?.toString() ?? "");
  const [pattern, setPattern] = useState(rule?.params.pattern ?? "");
  const [minRows, setMinRows] = useState(rule?.params.min_rows?.toString() ?? "1");
  const [sql, setSql] = useState(rule?.params.sql ?? "");
  const [formError, setFormError] = useState<string | null>(null);

  const datasource = datasources.find((d) => d.id === datasourceId);
  const isMssql = datasource?.db_type.code === "mssql";
  const isSqlSource = datasource ? ["postgresql", "mssql"].includes(datasource.db_type.code) : true;
  const { data: tables } = useTables(datasourceId ?? 0, { enabled: datasourceId !== null && !editing });
  const { data: table } = useTable(!editing && tableId !== null && !isTableLevel(ruleType) ? tableId : null);
  const availableTypes = ALL_TYPES.filter(
    (type) => (isSqlSource || type === "custom_sql") && !(isMssql && type === "regex")
  );

  const buildParams = (): QualityRuleParams | string => {
    switch (ruleType) {
      case "accepted_values": {
        const list = values.split("\n").map((v) => v.trim()).filter(Boolean);
        return list.length ? { values: list } : "List at least one accepted value.";
      }
      case "range": {
        const bounds = { min: parseBound(min), max: parseBound(max) };
        return bounds.min === null && bounds.max === null ? "Give a minimum, a maximum or both." : bounds;
      }
      case "regex":
      case "like":
        return pattern ? { pattern } : "A pattern is required.";
      case "row_count_min": {
        const parsed = Number(minRows);
        return Number.isInteger(parsed) && parsed >= 0 ? { min_rows: parsed } : "Minimum rows must be 0 or more.";
      }
      case "custom_sql":
        return sql.trim() ? { sql } : "The SQL query is required.";
      default:
        return {};
    }
  };

  const pending = create.isPending || update.isPending;

  const onSubmit = (event: React.FormEvent) => {
    event.preventDefault();
    setFormError(null);
    const params = buildParams();
    if (typeof params === "string") {
      setFormError(params);
      return;
    }
    const onError = (err: unknown) => setFormError(err instanceof Error ? err.message : "Failed to save the rule.");
    if (editing) {
      update.mutate(
        { ruleId: rule.id, input: { params, severity, is_enabled: isEnabled, description } },
        { onSuccess: onClose, onError }
      );
      return;
    }
    if (tableId === null) {
      setFormError("Pick a table.");
      return;
    }
    if (!isTableLevel(ruleType) && columnId === null) {
      setFormError("Pick a column.");
      return;
    }
    create.mutate(
      {
        ds_table: tableId,
        column: isTableLevel(ruleType) ? null : columnId,
        rule_type: ruleType,
        params,
        severity,
        is_enabled: isEnabled,
        description,
      },
      { onSuccess: onClose, onError }
    );
  };

  const fieldClass = "space-y-1 text-sm";
  const labelClass = "text-xs font-medium text-muted-foreground";

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()} title={editing ? "Edit rule" : "New quality rule"} size="lg">
      <form onSubmit={onSubmit} className="space-y-3">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <label className={fieldClass}>
            <span className={labelClass}>Data source</span>
            <Select
              aria-label="Data source"
              value={datasourceId ?? ""}
              disabled={editing}
              onChange={(event) => {
                const next = datasources.find((d) => d.id === Number(event.target.value));
                setDatasourceId(Number(event.target.value));
                setTableId(null);
                setColumnId(null);
                const code = next?.db_type.code ?? "";
                if (!["postgresql", "mssql"].includes(code)) setRuleType("custom_sql");
                else if (code === "mssql" && ruleType === "regex") setRuleType("like");
              }}
            >
              {editing && rule ? (
                <option value={rule.datasource_id}>{rule.datasource_name}</option>
              ) : (
                datasources.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name}
                  </option>
                ))
              )}
            </Select>
          </label>
          <label className={fieldClass}>
            <span className={labelClass}>Rule type</span>
            <Select
              aria-label="Rule type"
              value={ruleType}
              disabled={editing}
              onChange={(event) => setRuleType(event.target.value as QualityRuleType)}
            >
              {(editing ? [ruleType] : availableTypes).map((type) => (
                <option key={type} value={type}>
                  {RULE_TYPE_LABELS[type]}
                </option>
              ))}
            </Select>
            {isMssql && !editing && (
              <span className="block text-[11px] text-muted-foreground">
                SQL Server has no regular expressions — use a LIKE pattern.
              </span>
            )}
          </label>
          <label className={fieldClass}>
            <span className={labelClass}>Table</span>
            <Select
              aria-label="Table"
              value={tableId ?? ""}
              disabled={editing}
              onChange={(event) => {
                setTableId(event.target.value ? Number(event.target.value) : null);
                setColumnId(null);
              }}
            >
              {editing && rule ? (
                <option value={rule.ds_table}>{rule.table_name}</option>
              ) : (
                <>
                  <option value="">Pick a table…</option>
                  {(tables ?? []).map((t) => (
                    <option key={t.id} value={t.id}>
                      {t.schema_name}.{t.table_name}
                    </option>
                  ))}
                </>
              )}
            </Select>
          </label>
          {!isTableLevel(ruleType) && (
            <label className={fieldClass}>
              <span className={labelClass}>Column</span>
              <Select
                aria-label="Column"
                value={columnId ?? ""}
                disabled={editing || tableId === null}
                onChange={(event) => setColumnId(event.target.value ? Number(event.target.value) : null)}
              >
                {editing && rule ? (
                  <option value={rule.column ?? ""}>{rule.column_name}</option>
                ) : (
                  <>
                    <option value="">Pick a column…</option>
                    {(table?.columns ?? []).map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.name} ({c.data_type})
                      </option>
                    ))}
                  </>
                )}
              </Select>
            </label>
          )}
        </div>

        {ruleType === "accepted_values" && (
          <label className={fieldClass}>
            <span className={labelClass}>Accepted values (one per line)</span>
            <textarea
              aria-label="Accepted values"
              value={values}
              onChange={(event) => setValues(event.target.value)}
              rows={4}
              className="w-full rounded-lg border border-border bg-background px-3 py-2 font-mono text-xs"
            />
          </label>
        )}
        {ruleType === "range" && (
          <div className="grid grid-cols-2 gap-3">
            <label className={fieldClass}>
              <span className={labelClass}>Minimum</span>
              <Input aria-label="Minimum" value={min} onChange={(event) => setMin(event.target.value)} placeholder="e.g. 0 or 2020-01-01" />
            </label>
            <label className={fieldClass}>
              <span className={labelClass}>Maximum</span>
              <Input aria-label="Maximum" value={max} onChange={(event) => setMax(event.target.value)} />
            </label>
          </div>
        )}
        {(ruleType === "regex" || ruleType === "like") && (
          <label className={fieldClass}>
            <span className={labelClass}>{ruleType === "regex" ? "Regular expression (PostgreSQL ~)" : "LIKE pattern (% and _)"}</span>
            <Input aria-label="Pattern" value={pattern} onChange={(event) => setPattern(event.target.value)} className="font-mono" />
          </label>
        )}
        {ruleType === "row_count_min" && (
          <label className={fieldClass}>
            <span className={labelClass}>Minimum rows</span>
            <Input aria-label="Minimum rows" type="number" min={0} value={minRows} onChange={(event) => setMinRows(event.target.value)} />
          </label>
        )}
        {ruleType === "custom_sql" && (
          <label className={fieldClass}>
            <span className={labelClass}>
              A read-only SELECT returning one number: the count of violating rows (0 = passed)
            </span>
            <textarea
              aria-label="SQL"
              value={sql}
              onChange={(event) => setSql(event.target.value)}
              rows={5}
              className="w-full rounded-lg border border-border bg-background px-3 py-2 font-mono text-xs"
              placeholder="SELECT COUNT(*) FROM sales.orders WHERE amount < 0"
            />
          </label>
        )}

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <label className={fieldClass}>
            <span className={labelClass}>Severity</span>
            <Select aria-label="Severity" value={severity} onChange={(event) => setSeverity(event.target.value as QualitySeverity)}>
              <option value="info">Info</option>
              <option value="warning">Warning</option>
              <option value="error">Error</option>
            </Select>
          </label>
          <label className="flex items-center gap-2 pt-5 text-sm text-foreground">
            <Checkbox checked={isEnabled} onChange={(event) => setIsEnabled(event.target.checked)} />
            Enabled
          </label>
        </div>
        <label className={fieldClass}>
          <span className={labelClass}>Description</span>
          <Input aria-label="Description" value={description} onChange={(event) => setDescription(event.target.value)} />
        </label>

        {formError && <p className="text-sm text-error">{formError}</p>}
        <div className="flex justify-end gap-2">
          <Button type="button" variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" disabled={pending}>
            {pending ? "Saving…" : editing ? "Save" : "Create rule"}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
