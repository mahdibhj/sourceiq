"use client";

import { useEffect, useMemo, useState } from "react";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import {
  useAgentTools,
  useAutonomousRunTrace,
  useCancelAutonomousRun,
  useCharterEvalCases,
  useCharterRuns,
  useCharterVersions,
  useCharters,
  useCreateCharter,
  useCreateCharterEvalCase,
  useDeleteCharter,
  useDeleteCharterEvalCase,
  useEscalations,
  useResumeAutonomousRun,
  useRunAllCharterEvalCases,
  useRunCharter,
  useRunCharterEvalCase,
  useUpdateCharter,
} from "@/hooks/useAgentsStudio";
import { useDatasources } from "@/hooks/useCatalog";
import { cn } from "@/lib/utils/cn";
import type { AgentCharter, AgentCharterEvalCaseInput, AgentCharterInput } from "@/types/agentsStudio";

const DEFAULTS: AgentCharterInput = {
  name: "",
  objective: "",
  success_definition: "",
  out_of_scope: "",
  granted_tools: [],
  data_scope: {},
  write_authority: "draft_only",
  max_iterations: 20,
  max_tool_calls: 50,
  max_tokens: 200000,
  max_wall_clock_s: 600,
  max_cost_usd: 1,
  period: "month",
  period_max_cost_usd: 50,
  escalation_target: "",
  on_budget_exhausted: "escalate",
};

// The AgentCharter manager (autonomous agents N2, AUTONOMOUS_AGENT.md) — the
// authority contract an autonomous agent runs under: objective, a whitelist of
// tools (deny by default), graded write authority (capped at DRAFT_ONLY), hard
// budgets, and escalation. Every save snapshots an immutable version.
export function ChartersManager({
  open,
  onOpenChange,
  projectId,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  projectId: number;
}) {
  const charters = useCharters(projectId, open);
  const tools = useAgentTools(projectId, open);
  // Gated on `open` like the two queries above it — this dialog stays mounted
  // while closed, and fetching here would cache an empty datasource list under
  // the key the Agents Workspace picker shares.
  const datasources = useDatasources(projectId, { enabled: open });
  const createCharter = useCreateCharter(projectId);
  const updateCharter = useUpdateCharter(projectId);
  const deleteCharter = useDeleteCharter(projectId);
  const runCharter = useRunCharter(projectId);
  const [runsForId, setRunsForId] = useState<number | null>(null);
  const [runError, setRunError] = useState<string | null>(null);
  const charterRuns = useCharterRuns(projectId, runsForId);
  const escalations = useEscalations(projectId, open);
  const cancelRun = useCancelAutonomousRun(projectId);
  const resumeRun = useResumeAutonomousRun(projectId);
  const [resumeText, setResumeText] = useState<Record<number, string>>({});
  const [traceRunId, setTraceRunId] = useState<number | null>(null);
  const runTrace = useAutonomousRunTrace(projectId, traceRunId);
  const [evalForId, setEvalForId] = useState<number | null>(null);

  const [mode, setMode] = useState<"list" | "form">("list");
  const [editingId, setEditingId] = useState<number | null>(null);
  const [form, setForm] = useState<AgentCharterInput>(DEFAULTS);
  const [error, setError] = useState<string | null>(null);
  const [showHistory, setShowHistory] = useState(false);
  const versions = useCharterVersions(projectId, showHistory ? editingId : null);

  useEffect(() => {
    if (!open) {
      setMode("list");
      setEditingId(null);
      setForm(DEFAULTS);
      setError(null);
      setShowHistory(false);
      setEvalForId(null);
    }
  }, [open]);

  const openNew = () => {
    setForm(DEFAULTS);
    setEditingId(null);
    setError(null);
    setShowHistory(false);
    setMode("form");
  };

  const openEdit = (charter: AgentCharter) => {
    setForm({ ...charter });
    setEditingId(charter.id);
    setError(null);
    setShowHistory(false);
    setMode("form");
  };

  const set = <K extends keyof AgentCharterInput>(key: K, value: AgentCharterInput[K]) =>
    setForm((f) => ({ ...f, [key]: value }));

  const toggleTool = (slug: string) => {
    const current = form.granted_tools ?? [];
    set("granted_tools", current.includes(slug) ? current.filter((s) => s !== slug) : [...current, slug]);
  };

  const toggleDatasource = (id: number) => {
    const current = form.data_scope?.datasource_ids ?? [];
    const next = current.includes(id) ? current.filter((d) => d !== id) : [...current, id];
    set("data_scope", { ...form.data_scope, datasource_ids: next });
  };

  const save = async () => {
    setError(null);
    try {
      if (editingId !== null) {
        await updateCharter.mutateAsync({ id: editingId, input: form });
      } else {
        await createCharter.mutateAsync(form);
      }
      setMode("list");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to save the charter.");
    }
  };

  const grantedWriteTools = useMemo(
    () => (tools.data ?? []).filter((t) => (form.granted_tools ?? []).includes(t.slug) && t.authority === "write"),
    [tools.data, form.granted_tools]
  );

  const title = mode === "form" ? (editingId !== null ? "Edit charter" : "New charter") : "Agent charters";

  return (
    <Dialog open={open} onOpenChange={onOpenChange} title={title} size="lg">
      {mode === "list" ? (
        <div className="space-y-3">
          {(escalations.data?.length ?? 0) > 0 && (
            <div data-testid="escalation-inbox" className="space-y-2 rounded-lg border border-warning/40 bg-warning/5 p-2">
              <p className="text-xs font-semibold text-warning">
                Escalations — {escalations.data?.length} run(s) awaiting you
              </p>
              {escalations.data?.map((e) => (
                <div key={e.id} data-testid="escalation-row" className="space-y-1 rounded-md border border-border bg-background p-2 text-[11px]">
                  <div className="flex items-center gap-2">
                    <span className="font-medium text-foreground">
                      {e.charter_name} · run #{e.id}
                    </span>
                    <span className="text-muted-foreground">{e.pending_interrupt?.reason}</span>
                  </div>
                  {e.pending_interrupt?.gaps && e.pending_interrupt.gaps.length > 0 && (
                    <p className="text-muted-foreground">Gaps: {e.pending_interrupt.gaps.join("; ")}</p>
                  )}
                  <div className="flex items-center gap-1.5">
                    <input
                      data-testid="escalation-answer"
                      value={resumeText[e.id] ?? ""}
                      onChange={(ev) => setResumeText((t) => ({ ...t, [e.id]: ev.target.value }))}
                      placeholder="Guidance for the agent (optional)"
                      className="min-w-0 flex-1 rounded-md border border-border bg-background px-2 py-1 text-[11px] focus:outline-none focus:ring-2 focus:ring-primary"
                    />
                    <Button
                      data-testid="escalation-resume"
                      onClick={() => resumeRun.mutate({ runId: e.id, answer: resumeText[e.id] ?? "" })}
                      disabled={resumeRun.isPending}
                    >
                      Resume
                    </Button>
                    <button
                      type="button"
                      onClick={() => cancelRun.mutate(e.id)}
                      disabled={cancelRun.isPending}
                      className="shrink-0 text-error hover:underline disabled:opacity-50"
                    >
                      Cancel
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
          <div className="flex items-center justify-between">
            <p className="text-sm text-muted-foreground">
              The authority contract an autonomous agent runs under — objective, allowed tools, hard budgets,
              escalation. Every edit is versioned.
            </p>
            <Button data-testid="charter-new" onClick={openNew}>
              New charter
            </Button>
          </div>
          {(charters.data?.length ?? 0) === 0 ? (
            <p className="text-sm text-muted-foreground">
              {charters.isLoading ? "Loading…" : "No charters yet — create one to define an autonomous agent."}
            </p>
          ) : (
            <ul className="divide-y divide-border rounded-lg border border-border">
              {charters.data?.map((c) => (
                <li key={c.id} data-testid="charter-row" className="flex items-center gap-3 px-3 py-2">
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-sm font-medium text-foreground">{c.name}</p>
                    <p className="truncate text-xs text-muted-foreground">{c.objective}</p>
                  </div>
                  <span className="shrink-0 text-xs text-muted-foreground">
                    {c.granted_tools.length} tools · {c.write_authority} · ~${c.max_cost_usd}/run
                  </span>
                  <button
                    type="button"
                    data-testid="charter-run"
                    onClick={async () => {
                      setRunError(null);
                      setRunsForId(c.id);
                      try {
                        await runCharter.mutateAsync(c.id);
                      } catch (e) {
                        setRunError(e instanceof Error ? e.message : "Failed to launch the run.");
                      }
                    }}
                    disabled={runCharter.isPending}
                    className="shrink-0 text-xs font-medium text-primary hover:underline disabled:opacity-50"
                  >
                    Run
                  </button>
                  <button
                    type="button"
                    onClick={() => setRunsForId(runsForId === c.id ? null : c.id)}
                    className="shrink-0 text-xs text-muted-foreground hover:underline"
                  >
                    Runs
                  </button>
                  <button
                    type="button"
                    data-testid="charter-eval"
                    onClick={() => setEvalForId(evalForId === c.id ? null : c.id)}
                    className="shrink-0 text-xs text-muted-foreground hover:underline"
                  >
                    Eval
                  </button>
                  <button
                    type="button"
                    data-testid="charter-edit"
                    onClick={() => openEdit(c)}
                    className="shrink-0 text-xs text-primary hover:underline"
                  >
                    Edit
                  </button>
                  <button
                    type="button"
                    onClick={() => deleteCharter.mutate(c.id)}
                    disabled={deleteCharter.isPending}
                    className="shrink-0 text-xs text-error hover:underline disabled:opacity-50"
                  >
                    Delete
                  </button>
                </li>
              ))}
            </ul>
          )}
          {runsForId !== null && (
            <div data-testid="charter-runs" className="space-y-1 rounded-lg border border-border p-2">
              <div className="flex items-center justify-between">
                <p className="text-xs font-semibold text-foreground">Autonomous runs</p>
                {charterRuns.data?.pass_rate !== null && charterRuns.data?.pass_rate !== undefined && (
                  <p className="text-[11px] text-muted-foreground">
                    Critic PASS rate: {Math.round(charterRuns.data.pass_rate * 100)}%
                  </p>
                )}
              </div>
              {runError && <p className="text-[11px] text-error">{runError}</p>}
              {(charterRuns.data?.runs.length ?? 0) === 0 ? (
                <p className="text-[11px] text-muted-foreground">
                  {charterRuns.isLoading ? "Loading…" : "No runs yet."}
                </p>
              ) : (
                <ul className="modern-scrollbar max-h-44 space-y-1 overflow-y-auto">
                  {charterRuns.data?.runs.map((r) => (
                    <li key={r.id} className="rounded-md border border-border px-2 py-1 text-[11px]">
                      <div
                        data-testid="charter-run-row"
                        className="flex cursor-pointer items-center gap-2"
                        onClick={() => setTraceRunId(traceRunId === r.id ? null : r.id)}
                      >
                        <span
                          className={cn(
                            "h-1.5 w-1.5 shrink-0 rounded-full",
                            r.status === "failed"
                              ? "bg-error"
                              : r.status === "completed"
                                ? "bg-success"
                                : "bg-primary animate-pulse"
                          )}
                        />
                        <span className="font-medium text-foreground">Run #{r.id}</span>
                        <span className="text-muted-foreground">
                          {r.status} · {r.node_count} steps
                        </span>
                        {r.result?.critic_verdict && (
                          <span
                            className={cn(
                              "shrink-0 rounded px-1 text-[10px]",
                              r.result.critic_verdict === "PASS"
                                ? "bg-success/15 text-success"
                                : "bg-warning/15 text-warning"
                            )}
                          >
                            critic: {r.result.critic_verdict}
                          </span>
                        )}
                        {(r.status === "running" || r.status === "paused") && (
                          <button
                            type="button"
                            data-testid="run-cancel"
                            onClick={(ev) => {
                              ev.stopPropagation();
                              cancelRun.mutate(r.id);
                            }}
                            disabled={cancelRun.isPending}
                            className="ml-auto shrink-0 text-error hover:underline disabled:opacity-50"
                          >
                            Cancel
                          </button>
                        )}
                      </div>
                      {traceRunId === r.id && (
                        <div data-testid="run-trace" className="mt-1 space-y-0.5 border-t border-border pt-1">
                          {!runTrace.data ? (
                            <p className="text-muted-foreground">Loading trace…</p>
                          ) : (
                            <>
                              <p className="text-[10px] text-muted-foreground">
                                {runTrace.data.spend.llm_calls} LLM calls ·{" "}
                                {(runTrace.data.spend.total_tokens / 1000).toFixed(1)}k tokens · ~$
                                {runTrace.data.spend.estimated_cost_usd.toFixed(4)}
                              </p>
                              {runTrace.data.steps.length === 0 ? (
                                <p className="text-muted-foreground">No steps.</p>
                              ) : (
                                runTrace.data.steps.map((s, i) => (
                                  <div key={i} className="flex items-center gap-2">
                                    <span
                                      className={cn(
                                        "h-1 w-1 shrink-0 rounded-full",
                                        s.status === "failed" ? "bg-error" : "bg-success"
                                      )}
                                    />
                                    <span className="text-foreground">{s.node_type}</span>
                                    <span className="min-w-0 flex-1 truncate text-muted-foreground">
                                      {s.node_label}
                                      {s.error ? ` — ${s.error}` : ""}
                                    </span>
                                  </div>
                                ))
                              )}
                            </>
                          )}
                        </div>
                      )}
                      {r.result?.answer && (
                        <p className="mt-0.5 line-clamp-2 text-muted-foreground">{r.result.answer}</p>
                      )}
                      {r.result?.coverage && (
                        <p className="mt-0.5 text-[10px] italic text-muted-foreground">{r.result.coverage}</p>
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
          {evalForId !== null && <CharterEvalPanel projectId={projectId} charterId={evalForId} />}
        </div>
      ) : (
        <div className="max-h-[70vh] space-y-4 overflow-y-auto pr-1">
          {error && <p className="text-sm text-error">{error}</p>}

          <Section title="Intention">
            <Field label="Name">
              <Input data-testid="charter-name" value={form.name} onChange={(e) => set("name", e.target.value)} />
            </Field>
            <Field label="Objective">
              <textarea
                data-testid="charter-objective"
                rows={2}
                value={form.objective}
                onChange={(e) => set("objective", e.target.value)}
                className={textareaClass}
              />
            </Field>
            <Field label="Success definition (how the critic knows it worked)">
              <textarea
                rows={2}
                value={form.success_definition ?? ""}
                onChange={(e) => set("success_definition", e.target.value)}
                className={textareaClass}
              />
            </Field>
            <Field label="Out of scope (what it must NOT attempt)">
              <textarea
                rows={2}
                value={form.out_of_scope ?? ""}
                onChange={(e) => set("out_of_scope", e.target.value)}
                className={textareaClass}
              />
            </Field>
          </Section>

          <Section title="Authority — granted tools (deny by default)">
            <div className="grid grid-cols-2 gap-1.5">
              {(tools.data ?? []).map((t) => (
                <label key={t.slug} className="flex items-start gap-2 text-xs text-foreground">
                  <Checkbox
                    data-testid={`charter-tool-${t.slug}`}
                    checked={(form.granted_tools ?? []).includes(t.slug)}
                    onChange={() => toggleTool(t.slug)}
                    className="mt-0.5"
                  />
                  <span>
                    {t.title}
                    {t.authority === "write" && <span className="ml-1 text-warning">(write)</span>}
                    <span className="block text-[10px] text-muted-foreground">{t.description}</span>
                  </span>
                </label>
              ))}
            </div>
          </Section>

          <Section title="Authority — write & data scope">
            <Field label="Write authority">
              <Select
                data-testid="charter-write-authority"
                value={form.write_authority ?? "draft_only"}
                onChange={(e) => set("write_authority", e.target.value as AgentCharterInput["write_authority"])}
              >
                <option value="none">None (read-only)</option>
                <option value="draft_only">Draft only</option>
              </Select>
              <p className="mt-1 text-[10px] text-muted-foreground">
                Capped at Draft only — an agent is free on its path, never on its effect. A human always promotes.
              </p>
            </Field>
            <Field label="Data scope (data sources — none = all in project)">
              <div className="grid grid-cols-2 gap-1.5">
                {(datasources.data ?? []).map((ds) => (
                  <label key={ds.id} className="flex items-center gap-2 text-xs text-foreground">
                    <Checkbox
                      checked={(form.data_scope?.datasource_ids ?? []).includes(ds.id)}
                      onChange={() => toggleDatasource(ds.id)}
                    />
                    {ds.name}
                  </label>
                ))}
              </div>
            </Field>
            {grantedWriteTools.length > 0 && (
              <p className="text-[11px] text-warning">
                This charter grants a write-capable tool ({grantedWriteTools.map((t) => t.title).join(", ")}). Its
                effects still land as drafts only.
              </p>
            )}
          </Section>

          <Section title="Budgets (hard ceilings, enforced by the runtime)">
            <div className="grid grid-cols-2 gap-2">
              <Field label="Max iterations">
                <Input type="number" min={1} value={form.max_iterations ?? 20} onChange={(e) => set("max_iterations", Number(e.target.value))} />
              </Field>
              <Field label="Max tool calls">
                <Input type="number" min={1} value={form.max_tool_calls ?? 50} onChange={(e) => set("max_tool_calls", Number(e.target.value))} />
              </Field>
              <Field label="Max tokens">
                <Input type="number" min={1} value={form.max_tokens ?? 200000} onChange={(e) => set("max_tokens", Number(e.target.value))} />
              </Field>
              <Field label="Max wall-clock (s)">
                <Input type="number" min={1} value={form.max_wall_clock_s ?? 600} onChange={(e) => set("max_wall_clock_s", Number(e.target.value))} />
              </Field>
              <Field label="Max cost per run ($)">
                <Input data-testid="charter-max-cost" type="number" min={0} step={0.5} value={form.max_cost_usd ?? 1} onChange={(e) => set("max_cost_usd", Number(e.target.value))} />
              </Field>
              <Field label="Budget period">
                <Select value={form.period ?? "month"} onChange={(e) => set("period", e.target.value as AgentCharterInput["period"])}>
                  <option value="day">Per day</option>
                  <option value="week">Per week</option>
                  <option value="month">Per month</option>
                </Select>
              </Field>
              <Field label="Max cost per period ($)">
                <Input type="number" min={0} step={5} value={form.period_max_cost_usd ?? 50} onChange={(e) => set("period_max_cost_usd", Number(e.target.value))} />
              </Field>
            </div>
          </Section>

          <Section title="Escalation">
            <Field label="On budget exhausted">
              <Select value={form.on_budget_exhausted ?? "escalate"} onChange={(e) => set("on_budget_exhausted", e.target.value as AgentCharterInput["on_budget_exhausted"])}>
                <option value="halt">Halt</option>
                <option value="escalate">Escalate to a human</option>
                <option value="return_partial">Return partial result</option>
              </Select>
            </Field>
            <Field label="Escalation target (project role)">
              <Input value={form.escalation_target ?? ""} onChange={(e) => set("escalation_target", e.target.value)} placeholder="e.g. architect" />
            </Field>
          </Section>

          {editingId !== null && (
            <div className="space-y-1 border-t border-border pt-3">
              <button type="button" onClick={() => setShowHistory((v) => !v)} className="text-xs text-primary hover:underline">
                {showHistory ? "Hide version history" : "Show version history"}
              </button>
              {showHistory && (
                <ul className="modern-scrollbar max-h-32 space-y-0.5 overflow-y-auto text-[11px] text-muted-foreground">
                  {(versions.data ?? []).map((v) => (
                    <li key={v.id}>
                      v{v.version_number} · {new Date(v.created_at).toLocaleString()}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}

          <div className="flex justify-end gap-2 border-t border-border pt-3">
            <Button variant="secondary" onClick={() => setMode("list")}>
              Cancel
            </Button>
            <Button
              data-testid="charter-save"
              onClick={save}
              disabled={!form.name.trim() || !form.objective.trim() || createCharter.isPending || updateCharter.isPending}
            >
              {createCharter.isPending || updateCharter.isPending ? "Saving…" : "Save charter"}
            </Button>
          </div>
        </div>
      )}
    </Dialog>
  );
}

const EVAL_CASE_DEFAULTS: AgentCharterEvalCaseInput = {
  name: "",
  objective: "",
  assert_operator: "contains",
  assert_value: "",
};

const EVAL_STATUS_CLASS: Record<string, string> = {
  passed: "bg-success/15 text-success",
  failed: "bg-error/15 text-error",
  error: "bg-warning/15 text-warning",
  running: "bg-primary/15 text-primary",
  unknown: "bg-muted text-muted-foreground",
};

// The charter eval suite (autonomous agents N2, AUTONOMOUS_AGENT.md) — the
// non-regression harness of workflow test cases applied to charters. One
// case = an objective (blank means the charter's own) + an assertion on the
// run's final answer, replayed through the real reasoning loop under the
// charter's own contract. Without it, every prompt or budget tweak is an
// opinion rather than a measurement.
function CharterEvalPanel({ projectId, charterId }: { projectId: number; charterId: number }) {
  const cases = useCharterEvalCases(projectId, charterId);
  const createCase = useCreateCharterEvalCase(projectId, charterId);
  const deleteCase = useDeleteCharterEvalCase(projectId, charterId);
  const runCase = useRunCharterEvalCase(projectId, charterId);
  const runAll = useRunAllCharterEvalCases(projectId, charterId);
  const [draft, setDraft] = useState<AgentCharterEvalCaseInput>(EVAL_CASE_DEFAULTS);
  const [error, setError] = useState<string | null>(null);

  const rows = cases.data ?? [];
  // Pass rate over the cases that actually produced a verdict — an errored case
  // (the run never answered) is deliberately not counted as a failed assertion.
  const judged = rows.filter((c) => c.last_status === "passed" || c.last_status === "failed");
  const passed = judged.filter((c) => c.last_status === "passed").length;

  const guard = async (fn: () => Promise<unknown>) => {
    setError(null);
    try {
      await fn();
    } catch (e) {
      setError(e instanceof Error ? e.message : "The eval suite could not be run.");
    }
  };

  return (
    <div data-testid="charter-eval-panel" className="space-y-2 rounded-lg border border-border p-2">
      <div className="flex items-center justify-between">
        <p className="text-xs font-semibold text-foreground">
          Eval suite
          {judged.length > 0 && (
            <span className="ml-2 font-normal text-muted-foreground">
              {passed}/{judged.length} passing
            </span>
          )}
        </p>
        <button
          type="button"
          data-testid="eval-run-all"
          onClick={() => guard(() => runAll.mutateAsync())}
          disabled={runAll.isPending || rows.length === 0}
          className="text-xs font-medium text-primary hover:underline disabled:opacity-50"
        >
          Run all
        </button>
      </div>
      <p className="text-[10px] text-muted-foreground">
        Each case runs this charter for real — same tools, same budgets, same critic — then asserts on the final
        answer. Leave the objective blank to replay the charter&apos;s own.
      </p>
      {error && <p className="text-[11px] text-error">{error}</p>}

      {rows.length === 0 ? (
        <p className="text-[11px] text-muted-foreground">
          {cases.isLoading ? "Loading…" : "No cases yet — add one to measure this agent instead of guessing."}
        </p>
      ) : (
        <ul className="modern-scrollbar max-h-44 space-y-1 overflow-y-auto">
          {rows.map((c) => (
            <li key={c.id} data-testid="eval-case-row" className="rounded-md border border-border px-2 py-1 text-[11px]">
              <div className="flex items-center gap-2">
                <span className={cn("shrink-0 rounded px-1 text-[10px]", EVAL_STATUS_CLASS[c.last_status])}>
                  {c.last_status}
                </span>
                <span className="min-w-0 flex-1 truncate font-medium text-foreground">
                  {c.name || `Case #${c.id}`}
                </span>
                <span className="shrink-0 text-muted-foreground">
                  {c.assert_operator} “{c.assert_value}”
                </span>
                <button
                  type="button"
                  data-testid="eval-run"
                  onClick={() => guard(() => runCase.mutateAsync(c.id))}
                  disabled={runCase.isPending}
                  className="shrink-0 font-medium text-primary hover:underline disabled:opacity-50"
                >
                  Run
                </button>
                <button
                  type="button"
                  onClick={() => deleteCase.mutate(c.id)}
                  disabled={deleteCase.isPending}
                  className="shrink-0 text-error hover:underline disabled:opacity-50"
                >
                  Delete
                </button>
              </div>
              <p className="truncate text-[10px] italic text-muted-foreground">
                {c.objective || "(the charter's own objective)"}
              </p>
              {c.last_actual && <p className="line-clamp-2 text-muted-foreground">{c.last_actual}</p>}
              {c.last_run_at && (
                <p className="text-[10px] text-muted-foreground">
                  {new Date(c.last_run_at).toLocaleString()}
                  {c.last_critic_verdict ? ` · critic: ${c.last_critic_verdict}` : ""}
                  {c.last_cost_usd !== null ? ` · ~$${c.last_cost_usd.toFixed(4)}` : ""}
                </p>
              )}
            </li>
          ))}
        </ul>
      )}

      <div className="flex items-center gap-1.5 border-t border-border pt-2">
        <input
          data-testid="eval-new-name"
          value={draft.name ?? ""}
          onChange={(e) => setDraft((d) => ({ ...d, name: e.target.value }))}
          placeholder="Case name"
          className={evalInputClass}
        />
        <input
          data-testid="eval-new-objective"
          value={draft.objective ?? ""}
          onChange={(e) => setDraft((d) => ({ ...d, objective: e.target.value }))}
          placeholder="Objective (blank = the charter's)"
          className={evalInputClass}
        />
        <select
          data-testid="eval-new-operator"
          value={draft.assert_operator ?? "contains"}
          onChange={(e) =>
            setDraft((d) => ({ ...d, assert_operator: e.target.value as AgentCharterEvalCaseInput["assert_operator"] }))
          }
          className={evalInputClass}
        >
          <option value="contains">contains</option>
          <option value="equals">is equal</option>
          <option value="starts_with">starts with</option>
          <option value="ends_with">ends with</option>
          <option value="gte">&gt;=</option>
          <option value="lte">&lt;=</option>
          <option value="lt">&lt;</option>
          <option value="gt">&gt;</option>
        </select>
        <input
          data-testid="eval-new-value"
          value={draft.assert_value ?? ""}
          onChange={(e) => setDraft((d) => ({ ...d, assert_value: e.target.value }))}
          placeholder="Expected"
          className={evalInputClass}
        />
        <Button
          data-testid="eval-add"
          onClick={() =>
            guard(async () => {
              await createCase.mutateAsync(draft);
              setDraft(EVAL_CASE_DEFAULTS);
            })
          }
          disabled={!(draft.assert_value ?? "").trim() || createCase.isPending}
        >
          Add
        </Button>
      </div>
    </div>
  );
}

const evalInputClass =
  "min-w-0 flex-1 rounded-md border border-border bg-background px-2 py-1 text-[11px] focus:outline-none focus:ring-2 focus:ring-primary";

const textareaClass =
  "w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary";

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="space-y-2">
      <h4 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">{title}</h4>
      {children}
    </div>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="space-y-1">
      <label className="text-xs font-medium text-muted-foreground">{label}</label>
      {children}
    </div>
  );
}
