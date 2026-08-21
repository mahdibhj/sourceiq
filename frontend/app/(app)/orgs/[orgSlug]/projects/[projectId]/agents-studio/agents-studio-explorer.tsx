"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { StatusPill } from "@/components/ui/status-pill";
import { SortableTh, sortRows, useTableSort } from "@/components/ui/table-sort";
import {
  useCreateFromTemplate,
  useCreateWorkflow,
  useDeleteWorkflow,
  useDuplicateWorkflow,
  usePlanAgent,
  useUpdateWorkflow,
  useWorkflows,
  useWorkflowTemplates,
} from "@/hooks/useAgentsStudio";
import { useCurrentUser } from "@/hooks/useAccounts";
import { useDatasources } from "@/hooks/useCatalog";
import { ChartersManager } from "./charters-manager";
import type { WorkflowListItem, WorkflowStatus } from "@/types/agentsStudio";

const STATUS_TONE: Record<WorkflowStatus, "neutral" | "warning" | "success" | "info"> = {
  draft: "warning",
  active: "success",
  archived: "neutral",
  // Legacy — a platform-wide default agent, not
  // just another lifecycle stage, so it gets the app's "notable/informational"
  // tone (bg-primary/10) rather than sharing neutral/archived's tone.
  legacy: "info",
};

// Quick status toggle, hover-revealed — separate
// from the Edit dialog's Status <select>, which still only offers
// draft/active/archived unchanged. Hovering the pill reveals Draft/Active as
// one-click options, plus Legacy — only when the viewer is a superuser
// (useCurrentUser().data?.is_superuser, backend/apps/accounts's
// UserSummarySerializer) — enforced again server-side regardless
// (WorkflowDefinitionSerializer.validate_status), so this is a UI
// convenience, not the actual guardrail. Archived isn't offered here at all,
// same as the user's own description of this control (Draft/Active, +Legacy
// for superusers) — it stays reachable only via the Edit dialog.
function EditableStatusPill({
  workflowId,
  projectId,
  status,
  canSetLegacy,
}: {
  workflowId: number;
  projectId: number;
  status: WorkflowStatus;
  canSetLegacy: boolean;
}) {
  const updateWorkflow = useUpdateWorkflow(workflowId, projectId);
  const options: WorkflowStatus[] = canSetLegacy ? ["draft", "active", "legacy"] : ["draft", "active"];

  return (
    <div className="group/status relative inline-block" onClick={(e) => e.stopPropagation()}>
      <StatusPill tone={STATUS_TONE[status]}>{status}</StatusPill>
      {/* No margin/gap between the pill and this menu —
          the pill's own wrapper is `position: relative`, sized to just the
          pill itself (this menu is absolutely positioned, so it doesn't
          contribute to that box). A gap here is dead space nothing is
          listening for hover on, so moving the cursor from the pill toward
          an option closed the menu before it arrived. `pt-1` (padding, not
          margin) keeps the same visual breathing room while staying inside
          this element's own hoverable box. */}
      <div className="invisible absolute left-0 top-full z-10 flex gap-1 whitespace-nowrap pt-1 opacity-0 transition-opacity group-hover/status:visible group-hover/status:opacity-100">
        <div className="flex gap-1 rounded-lg border border-border bg-background p-1 shadow-lg">
          {options.map((option) => (
            <button
              key={option}
              type="button"
              disabled={option === status || updateWorkflow.isPending}
              onClick={() => updateWorkflow.mutate({ status: option })}
              className="disabled:cursor-default disabled:opacity-40"
            >
              <StatusPill tone={STATUS_TONE[option]}>{option}</StatusPill>
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}

export function AgentsStudioExplorer({ projectId, orgSlug }: { projectId: number; orgSlug: string }) {
  const { data: workflows, isLoading } = useWorkflows(projectId);
  const { data: currentUser } = useCurrentUser();
  const deleteWorkflow = useDeleteWorkflow(projectId);
  const duplicateWorkflow = useDuplicateWorkflow(projectId);
  const [newOpen, setNewOpen] = useState(false);
  const [planOpen, setPlanOpen] = useState(false);
  const [chartersOpen, setChartersOpen] = useState(false);
  const [editTarget, setEditTarget] = useState<WorkflowListItem | null>(null);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [duplicateError, setDuplicateError] = useState<string | null>(null);
  const router = useRouter();
  const { sort, toggleSort } = useTableSort<"name" | "node_count" | "edge_count" | "status" | "updated_at">();

  const base = `/orgs/${orgSlug}/projects/${projectId}/agents-studio`;

  const handleDelete = async (id: number) => {
    setDeleteError(null);
    try {
      await deleteWorkflow.mutateAsync(id);
    } catch (e) {
      setDeleteError(e instanceof Error ? e.message : "Failed to delete workflow.");
    }
  };

  const handleDuplicate = async (id: number) => {
    setDuplicateError(null);
    try {
      await duplicateWorkflow.mutateAsync(id);
    } catch (e) {
      setDuplicateError(e instanceof Error ? e.message : "Failed to duplicate workflow.");
    }
  };

  if (isLoading) return <p className="p-4 text-sm text-muted-foreground">Loading…</p>;

  return (
    <div className="flex-1 space-y-6 overflow-y-auto p-4">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-lg font-semibold text-foreground">Agents Studio</h1>
          <p className="text-sm text-muted-foreground">
            Compose custom automations on top of Schema Explorer, Business Rules & KPIs and SQL Intelligence — additive to their existing
            fixed pipeline, not a replacement for it.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button variant="secondary" data-testid="charters-open" onClick={() => setChartersOpen(true)}>
            Charters
          </Button>
          <Button variant="secondary" data-testid="plan-agent-open" onClick={() => setPlanOpen(true)}>
            Plan an agent
          </Button>
          <Button onClick={() => setNewOpen(true)}>New workflow</Button>
        </div>
      </div>

      {deleteError && <p className="text-sm text-error">{deleteError}</p>}
      {duplicateError && <p className="text-sm text-error">{duplicateError}</p>}

      {!workflows || workflows.length === 0 ? (
        <p className="text-sm text-muted-foreground">No workflows yet — create one to start wiring nodes together.</p>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-border">
          <table className="w-full text-sm">
            <thead className="bg-muted/50 text-left text-xs text-muted-foreground">
              <tr>
                <SortableTh sortKey="name" sort={sort} onToggle={toggleSort} className="px-3 py-2">
                  Name
                </SortableTh>
                <SortableTh sortKey="node_count" sort={sort} onToggle={toggleSort} className="px-3 py-2">
                  Nodes
                </SortableTh>
                <SortableTh sortKey="edge_count" sort={sort} onToggle={toggleSort} className="px-3 py-2">
                  Edges
                </SortableTh>
                <SortableTh sortKey="status" sort={sort} onToggle={toggleSort} className="px-3 py-2">
                  Status
                </SortableTh>
                <SortableTh sortKey="updated_at" sort={sort} onToggle={toggleSort} className="px-3 py-2">
                  Updated
                </SortableTh>
                <th className="px-3 py-2" />
              </tr>
            </thead>
            <tbody>
              {sortRows(workflows, sort, {
                name: (w) => w.name,
                node_count: (w) => w.node_count,
                edge_count: (w) => w.edge_count,
                status: (w) => w.status,
                updated_at: (w) => w.updated_at,
              }).map((w) => (
                <tr
                  key={w.id}
                  className="cursor-pointer border-t border-border hover:bg-muted/30"
                  onClick={() => router.push(`${base}/${w.id}`)}
                >
                  <td className="px-3 py-2 font-medium text-foreground">{w.name}</td>
                  <td className="px-3 py-2 text-muted-foreground">{w.node_count}</td>
                  <td className="px-3 py-2 text-muted-foreground">{w.edge_count}</td>
                  <td className="px-3 py-2">
                    <EditableStatusPill
                      workflowId={w.id}
                      projectId={projectId}
                      status={w.status}
                      canSetLegacy={!!currentUser?.is_superuser}
                    />
                  </td>
                  <td className="px-3 py-2 text-muted-foreground">{new Date(w.updated_at).toLocaleString()}</td>
                  <td className="px-3 py-2">
                    <div className="flex justify-end gap-3 text-right">
                      <button
                        type="button"
                        aria-label={`Edit ${w.name}`}
                        title="Edit workflow"
                        onClick={(e) => {
                          e.stopPropagation();
                          setEditTarget(w);
                        }}
                        className="text-muted-foreground hover:underline"
                      >
                        Edit
                      </button>
                      <button
                        type="button"
                        aria-label={`Duplicate ${w.name}`}
                        title="Duplicate workflow"
                        onClick={(e) => {
                          e.stopPropagation();
                          handleDuplicate(w.id);
                        }}
                        disabled={duplicateWorkflow.isPending}
                        className="text-muted-foreground hover:underline disabled:opacity-50"
                      >
                        Duplicate
                      </button>
                      <button
                        type="button"
                        aria-label={`Delete ${w.name}`}
                        title="Delete workflow"
                        onClick={(e) => {
                          e.stopPropagation();
                          handleDelete(w.id);
                        }}
                        disabled={deleteWorkflow.isPending}
                        className="text-error hover:underline disabled:opacity-50"
                      >
                        Delete
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <NewWorkflowDialog
        open={newOpen}
        onOpenChange={setNewOpen}
        projectId={projectId}
        onCreated={(id) => router.push(`${base}/${id}`)}
      />
      <PlanAgentDialog
        open={planOpen}
        onOpenChange={setPlanOpen}
        projectId={projectId}
        onPlanned={(id) => router.push(`${base}/${id}`)}
      />
      <ChartersManager open={chartersOpen} onOpenChange={setChartersOpen} projectId={projectId} />
      <EditWorkflowDialog
        open={editTarget !== null}
        onOpenChange={(open) => {
          if (!open) setEditTarget(null);
        }}
        projectId={projectId}
        workflow={editTarget}
      />
    </div>
  );
}

function EditWorkflowDialog({
  open,
  onOpenChange,
  projectId,
  workflow,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  projectId: number;
  workflow: WorkflowListItem | null;
}) {
  // workflow is only ever null transiently (before a row's Edit button is
  // clicked the first time) — the mutation is never actually fired in that
  // state, so the placeholder id is harmless.
  const updateWorkflow = useUpdateWorkflow(workflow?.id ?? 0, projectId);
  const { data: currentUser } = useCurrentUser();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [status, setStatus] = useState<WorkflowStatus>("draft");
  const [isTemplate, setIsTemplate] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!workflow) return;
    setName(workflow.name);
    setDescription(workflow.description);
    setStatus(workflow.status);
    setIsTemplate(workflow.is_template);
    setError(null);
  }, [workflow]);

  const handleSubmit = async () => {
    if (!workflow) return;
    setError(null);
    try {
      await updateWorkflow.mutateAsync({ name, description, status, is_template: isTemplate });
      onOpenChange(false);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to update workflow.");
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange} title="Edit workflow">
      <div className="space-y-3">
        {error && <p className="text-sm text-error">{error}</p>}
        <div className="space-y-1">
          <label className="text-sm font-medium text-foreground">Name</label>
          <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Nightly catalog check" />
        </div>
        <div className="space-y-1">
          <label className="text-sm font-medium text-foreground">Description</label>
          <textarea
            rows={2}
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
          />
        </div>
        <div className="space-y-1">
          <label className="text-sm font-medium text-foreground">Status</label>
          <Select value={status} onChange={(e) => setStatus(e.target.value as WorkflowStatus)}>
            <option value="draft">Draft</option>
            <option value="active">Active</option>
            <option value="archived">Archived</option>
            {/* Legacy — only offered here when
                the workflow already is Legacy (so this <select> never shows
                blank for it) or the viewer is a superuser (so they can also
                set it from this dialog, not just the status pill's hover
                menu). Server-side validate_status is the real guardrail
                either way. */}
            {(status === "legacy" || currentUser?.is_superuser) && <option value="legacy">Legacy</option>}
          </Select>
          {status === "active" && (
            <p className="text-xs text-muted-foreground">
              Active is what makes this workflow selectable as an Agent in Agents Workspace (when it has a Prompt
              trigger whose Type is Explore Data Source).
            </p>
          )}
          {status === "legacy" && (
            <p className="text-xs text-muted-foreground">
              Legacy makes this workflow selectable as an Agent from every project, in every organization — not just
              this one.
            </p>
          )}
        </div>
        <label className="flex items-start gap-2 text-sm text-foreground">
          <Checkbox
            data-testid="edit-is-template"
            checked={isTemplate}
            onChange={(e) => setIsTemplate(e.target.checked)}
            className="mt-0.5"
          />
          <span>
            Use as a template
            <span className="block text-xs text-muted-foreground">
              Offered in &quot;Start from template&quot; when creating a new workflow in this project. Combine with
              Legacy status to share it across every project.
            </span>
          </span>
        </label>
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button onClick={handleSubmit} disabled={!name.trim() || updateWorkflow.isPending}>
            {updateWorkflow.isPending ? "Saving…" : "Save"}
          </Button>
        </div>
      </div>
    </Dialog>
  );
}

function PlanAgentDialog({
  open,
  onOpenChange,
  projectId,
  onPlanned,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  projectId: number;
  onPlanned: (id: number) => void;
}) {
  const planAgent = usePlanAgent(projectId);
  // Gated on `open` — this dialog stays mounted while closed, and fetching here
  // would cache an empty datasource list under the key other screens share.
  const datasources = useDatasources(projectId, { enabled: open });
  const [objective, setObjective] = useState("");
  const [datasourceId, setDatasourceId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async () => {
    if (!objective.trim() || datasourceId === null) return;
    setError(null);
    try {
      const workflow = await planAgent.mutateAsync({ objective: objective.trim(), datasource_id: datasourceId });
      setObjective("");
      setDatasourceId(null);
      onOpenChange(false);
      onPlanned(workflow.id);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to plan the agent.");
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange} title="Plan an agent">
      <div className="space-y-3">
        <p className="text-sm text-muted-foreground">
          Describe what the agent should do. The planner drafts a workflow you can review, edit and run — nothing
          executes until you do.
        </p>
        {error && <p className="text-sm text-error">{error}</p>}
        <div className="space-y-1">
          <label className="text-sm font-medium text-foreground">Objective</label>
          <textarea
            data-testid="plan-objective"
            rows={3}
            value={objective}
            onChange={(e) => setObjective(e.target.value)}
            placeholder="e.g. Summarize last quarter's revenue by product category from the sales datasource"
            className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
          />
        </div>
        <div className="space-y-1">
          <label className="text-sm font-medium text-foreground">Data source</label>
          <Select
            data-testid="plan-datasource"
            value={datasourceId ?? ""}
            onChange={(e) => setDatasourceId(e.target.value ? Number(e.target.value) : null)}
          >
            <option value="">— pick a data source —</option>
            {(datasources.data ?? []).map((ds) => (
              <option key={ds.id} value={ds.id}>
                {ds.name}
              </option>
            ))}
          </Select>
        </div>
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button
            data-testid="plan-submit"
            onClick={handleSubmit}
            disabled={!objective.trim() || datasourceId === null || planAgent.isPending}
          >
            {planAgent.isPending ? "Planning…" : "Plan"}
          </Button>
        </div>
      </div>
    </Dialog>
  );
}

function NewWorkflowDialog({
  open,
  onOpenChange,
  projectId,
  onCreated,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  projectId: number;
  onCreated: (id: number) => void;
}) {
  const createWorkflow = useCreateWorkflow(projectId);
  const createFromTemplate = useCreateFromTemplate(projectId);
  const templates = useWorkflowTemplates(projectId, open);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [templateId, setTemplateId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  const pending = createWorkflow.isPending || createFromTemplate.isPending;

  const handleSubmit = async () => {
    setError(null);
    try {
      // "Start from template" clones the chosen template into this project (a
      // fresh draft) and ignores the name/description fields — the clone is
      // named "{template} (copy)" server-side, editable afterwards.
      const workflow =
        templateId !== null
          ? await createFromTemplate.mutateAsync(templateId)
          : await createWorkflow.mutateAsync({ name, description });
      setName("");
      setDescription("");
      setTemplateId(null);
      onOpenChange(false);
      onCreated(workflow.id);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to create workflow.");
    }
  };

  const fromTemplate = templateId !== null;

  return (
    <Dialog open={open} onOpenChange={onOpenChange} title="New workflow">
      <div className="space-y-3">
        {error && <p className="text-sm text-error">{error}</p>}
        {(templates.data?.length ?? 0) > 0 && (
          <div className="space-y-1">
            <label className="text-sm font-medium text-foreground">Start from template</label>
            <Select
              data-testid="new-template-select"
              value={templateId ?? ""}
              onChange={(e) => setTemplateId(e.target.value ? Number(e.target.value) : null)}
            >
              <option value="">Blank workflow</option>
              {templates.data?.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.name}
                  {t.status === "legacy" ? " (platform)" : ""}
                </option>
              ))}
            </Select>
            <p className="text-xs text-muted-foreground">
              A copy of the template&apos;s full graph, created as a draft you can edit.
            </p>
          </div>
        )}
        <div className="space-y-1">
          <label className="text-sm font-medium text-foreground">Name</label>
          <Input
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="e.g. Nightly catalog check"
            disabled={fromTemplate}
          />
        </div>
        <div className="space-y-1">
          <label className="text-sm font-medium text-foreground">Description</label>
          <textarea
            rows={2}
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            disabled={fromTemplate}
            className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary disabled:opacity-50"
          />
        </div>
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button
            data-testid="new-workflow-submit"
            onClick={handleSubmit}
            disabled={pending || (!fromTemplate && !name.trim())}
          >
            {pending ? "Creating…" : fromTemplate ? "Create from template" : "Create"}
          </Button>
        </div>
      </div>
    </Dialog>
  );
}
