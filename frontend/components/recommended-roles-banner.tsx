"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { StatusPill } from "@/components/ui/status-pill";
import { useRecommendedPlan } from "@/hooks/usePermissions";
import { applyRecommendedPlan } from "@/lib/actions/authz";
import type { RecommendedChange } from "@/types/authz";

/**
 * The hardening of §4, offered rather than imposed.
 *
 * The banner only appears when something would actually change, and the
 * dialog shows the diff *before* anything is written — the plan displayed is
 * the plan applied, computed by the same function on the server. This is the
 * whole of D-11 in one screen: the platform templates stay at the behaviour
 * the product shipped with, and moving off them is a decision somebody makes,
 * with the number of affected people in front of them.
 */
export function RecommendedRolesBanner({
  orgSlug,
  canManage,
  onApplied,
}: {
  orgSlug: string;
  canManage: boolean;
  onApplied: () => void;
}) {
  const planQuery = useRecommendedPlan(orgSlug, canManage);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const plan = planQuery.data;
  if (!canManage || !plan || plan.up_to_date) return null;

  const affected = plan.changes.reduce((total, change) => total + change.assignment_count, 0);

  const apply = async () => {
    setBusy(true);
    setError(null);
    const result = await applyRecommendedPlan(orgSlug);
    setBusy(false);
    if (!result.ok) {
      setError(result.error);
      return;
    }
    setOpen(false);
    planQuery.refetch();
    onApplied();
  };

  return (
    <div className="flex flex-wrap items-center gap-3 rounded-lg border border-border bg-muted px-3 py-2">
      <div className="min-w-0">
        <p className="text-sm font-medium text-foreground">Recommended roles available</p>
        <p className="text-xs text-muted-foreground">
          {plan.changes.length} {plan.changes.length === 1 ? "role differs" : "roles differ"} from what
          this product recommends, affecting {affected} {affected === 1 ? "assignment" : "assignments"}.
          Nothing changes until you apply it.
        </p>
      </div>
      <Button className="ml-auto" variant="secondary" onClick={() => setOpen(true)}>
        Review changes
      </Button>

      <Dialog open={open} onOpenChange={setOpen} title="Apply the recommended roles?">
        <div className="max-h-[60vh] space-y-4 overflow-y-auto">
          {error && (
            <div role="alert" className="rounded-lg border border-error/30 bg-error/10 px-3 py-2 text-sm text-error">
              {error}
            </div>
          )}
          <p className="text-sm text-muted-foreground">
            Each role below is copied into this organization with the recommended permissions, and the
            people holding it are moved onto the copy. The platform templates are left untouched, so
            you can always compare against what the product shipped with.
          </p>
          {plan.changes.map((change) => (
            <ChangeCard key={`${change.scope}:${change.code}`} change={change} />
          ))}
        </div>
        <div className="mt-4 flex justify-end gap-2">
          <Button variant="secondary" onClick={() => setOpen(false)}>
            Cancel
          </Button>
          <Button onClick={apply} disabled={busy}>
            {busy ? "Applying…" : `Apply to ${affected} assignment(s)`}
          </Button>
        </div>
      </Dialog>
    </div>
  );
}

function ChangeCard({ change }: { change: RecommendedChange }) {
  const modules = Object.keys(change.grid_diff).sort();
  return (
    <div className="rounded-lg border border-border p-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium text-foreground">{change.name}</span>
        <StatusPill tone="neutral">{change.scope}</StatusPill>
        <StatusPill tone="neutral">
          {change.assignment_count} {change.assignment_count === 1 ? "holder" : "holders"}
        </StatusPill>
      </div>

      {change.project_access && (
        <p className="mt-2 text-sm text-muted-foreground">
          Access to projects: <code>{change.project_access.before}</code> →{" "}
          <code className="text-foreground">{change.project_access.after}</code>
        </p>
      )}

      {modules.length > 0 && (
        <table className="mt-2 w-full text-xs">
          <tbody>
            {modules.map((module) => (
              <tr key={module} className="border-t border-border">
                <td className="py-1 pr-3 font-medium text-foreground">{module}</td>
                <td className="py-1 pr-2 text-muted-foreground line-through">
                  {change.grid_diff[module].before.join(", ") || "—"}
                </td>
                <td className="py-1 text-foreground">
                  {change.grid_diff[module].after.join(", ") || "—"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
