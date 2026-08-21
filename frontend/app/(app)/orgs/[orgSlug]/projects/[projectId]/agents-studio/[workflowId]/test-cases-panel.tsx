"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { useDatasources } from "@/hooks/useCatalog";
import {
  useCreateTestCase,
  useDeleteTestCase,
  useRunTestCase,
  useTestCases,
} from "@/hooks/useAgentsStudio";
import { cn } from "@/lib/utils/cn";
import {
  EXECUTE_QUERY_SUCCESS_CONDITION_OPERATORS,
  SUCCESS_CONDITION_OPERATOR_LABELS,
  type SuccessConditionOperator,
} from "@/types/agentsStudio";

// The Tests panel — an agent's saved
// evaluation cases: each is a sample input + an assertion on the final reply,
// replayable in one click, with a pass/fail/error verdict. Anti-regression for
// agents.
export function TestCasesPanel({ workflowId, projectId }: { workflowId: number; projectId: number }) {
  const cases = useTestCases(workflowId, true);
  const datasources = useDatasources(projectId);
  const createCase = useCreateTestCase(workflowId);
  const deleteCase = useDeleteTestCase(workflowId);
  const runCase = useRunTestCase(workflowId);

  const [adding, setAdding] = useState(false);
  const [name, setName] = useState("");
  const [input, setInput] = useState("");
  const [datasourceId, setDatasourceId] = useState<number | null>(null);
  const [operator, setOperator] = useState<SuccessConditionOperator>("contains");
  const [value, setValue] = useState("");

  const resetForm = () => {
    setName("");
    setInput("");
    setDatasourceId(null);
    setOperator("contains");
    setValue("");
    setAdding(false);
  };

  const submit = async () => {
    if (!input.trim() || datasourceId === null) return;
    await createCase.mutateAsync({
      name: name.trim(),
      input: input.trim(),
      datasource: datasourceId,
      assert_operator: operator,
      assert_value: value,
    });
    resetForm();
  };

  const verdictDot = (statusValue: string) =>
    statusValue === "passed"
      ? "bg-success"
      : statusValue === "failed"
        ? "bg-error"
        : statusValue === "error"
          ? "bg-warning"
          : statusValue === "running"
            ? "bg-primary animate-pulse"
            : "bg-muted-foreground/40";

  return (
    <div data-testid="test-cases-panel" className="space-y-2">
      <div className="flex items-center justify-between">
        <p className="text-xs font-semibold text-foreground">Test cases</p>
        <button
          type="button"
          data-testid="test-case-add"
          onClick={() => setAdding((v) => !v)}
          className="text-[11px] font-medium text-primary hover:underline"
        >
          {adding ? "Cancel" : "+ Add"}
        </button>
      </div>

      {adding && (
        <div className="space-y-1.5 rounded-lg border border-border p-2" data-testid="test-case-form">
          <input
            data-testid="test-case-name"
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="Name (optional)"
            className="w-full rounded-md border border-border bg-background px-2 py-1 text-[11px] focus:outline-none focus:ring-1 focus:ring-primary"
          />
          <textarea
            data-testid="test-case-input"
            rows={2}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="Sample input…"
            className="w-full rounded-md border border-border bg-background px-2 py-1 text-[11px] focus:outline-none focus:ring-1 focus:ring-primary"
          />
          <select
            data-testid="test-case-datasource"
            value={datasourceId ?? ""}
            onChange={(e) => setDatasourceId(e.target.value ? Number(e.target.value) : null)}
            className="w-full rounded-md border border-border bg-background px-2 py-1 text-[11px] focus:outline-none focus:ring-1 focus:ring-primary"
          >
            <option value="">— data source —</option>
            {(datasources.data ?? []).map((ds) => (
              <option key={ds.id} value={ds.id}>
                {ds.name}
              </option>
            ))}
          </select>
          <div className="flex items-center gap-1.5">
            <span className="text-[11px] text-muted-foreground">Reply</span>
            <select
              data-testid="test-case-operator"
              value={operator}
              onChange={(e) => setOperator(e.target.value as SuccessConditionOperator)}
              className="rounded-md border border-border bg-background px-1.5 py-1 text-[11px] focus:outline-none focus:ring-1 focus:ring-primary"
            >
              {EXECUTE_QUERY_SUCCESS_CONDITION_OPERATORS.map((op) => (
                <option key={op} value={op}>
                  {SUCCESS_CONDITION_OPERATOR_LABELS[op]}
                </option>
              ))}
            </select>
            <input
              data-testid="test-case-value"
              value={value}
              onChange={(e) => setValue(e.target.value)}
              placeholder="expected…"
              className="min-w-0 flex-1 rounded-md border border-border bg-background px-2 py-1 text-[11px] focus:outline-none focus:ring-1 focus:ring-primary"
            />
          </div>
          <Button data-testid="test-case-save" onClick={submit} disabled={!input.trim() || datasourceId === null || createCase.isPending}>
            {createCase.isPending ? "Saving…" : "Save case"}
          </Button>
        </div>
      )}

      {(cases.data?.length ?? 0) === 0 ? (
        <p className="text-[11px] text-muted-foreground">
          {cases.isLoading ? "Loading…" : "No test cases yet. Add one to lock in expected behavior."}
        </p>
      ) : (
        <ul className="modern-scrollbar max-h-72 space-y-1 overflow-y-auto">
          {cases.data?.map((tc) => (
            <li key={tc.id} className="rounded-md border border-border">
              <div className="flex items-center gap-2 px-2 py-1.5">
                <span className={cn("h-1.5 w-1.5 shrink-0 rounded-full", verdictDot(tc.last_status))} />
                <div className="min-w-0 flex-1">
                  <p className="truncate text-[11px] font-medium text-foreground">
                    {tc.name || tc.input}
                  </p>
                  <p className="truncate text-[10px] text-muted-foreground">
                    reply {SUCCESS_CONDITION_OPERATOR_LABELS[tc.assert_operator]} “{tc.assert_value}”
                  </p>
                </div>
                <button
                  type="button"
                  data-testid="test-case-run"
                  onClick={() => runCase.mutate(tc.id)}
                  disabled={tc.last_status === "running"}
                  className="shrink-0 rounded border border-border px-1.5 py-0.5 text-[10px] text-foreground hover:bg-muted disabled:opacity-50"
                >
                  {tc.last_status === "running" ? "…" : "Run"}
                </button>
                <button
                  type="button"
                  onClick={() => deleteCase.mutate(tc.id)}
                  className="shrink-0 text-[11px] text-muted-foreground hover:text-error"
                  aria-label="Delete test case"
                >
                  ×
                </button>
              </div>
              {(tc.last_status === "failed" || tc.last_status === "error") && tc.last_actual && (
                <p className="border-t border-border px-2 py-1 text-[10px] text-muted-foreground">
                  Got: <span className="font-mono">{tc.last_actual.slice(0, 200)}</span>
                </p>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
