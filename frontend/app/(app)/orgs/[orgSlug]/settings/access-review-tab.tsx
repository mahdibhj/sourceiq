"use client";

import { useMemo, useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { StatusPill } from "@/components/ui/status-pill";
import { AuditLogPanel } from "@/components/audit-log-panel";
import { useAccessReview, useInheritedAccess } from "@/hooks/usePermissions";
import { revokeInheritedAccess } from "@/lib/actions/authz";
import type { AccessReviewRow, InheritedAccessEntry } from "@/types/authz";

/**
 * The screen shown in a security questionnaire: who has what, and why.
 *
 * Three panels, three different questions. **Inherited access** is the urgent
 * one — people reading projects nobody ever gave them, the C-2 hole this
 * chantier opened up. The **review table** is the exhaustive artefact,
 * downloadable as CSV for an auditor: who has what, right now. The **audit
 * trail** is the other half of that question: how it got that way, and who
 * decided.
 */
export function AccessReviewTab({
  orgSlug,
  canManageMembers,
}: {
  orgSlug: string;
  canManageMembers: boolean;
}) {
  return (
    <div className="space-y-6">
      <InheritedAccessPanel orgSlug={orgSlug} canManage={canManageMembers} />
      <ReviewTable orgSlug={orgSlug} />
      <AuditLogPanel orgSlug={orgSlug} />
    </div>
  );
}

function InheritedAccessPanel({ orgSlug, canManage }: { orgSlug: string; canManage: boolean }) {
  const query = useInheritedAccess(orgSlug, canManage);
  const [confirming, setConfirming] = useState<InheritedAccessEntry[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!canManage) return null;
  if (query.isLoading) return <p className="text-sm text-muted-foreground">Checking inherited access…</p>;

  const entries = query.data ?? [];
  if (entries.length === 0) {
    return (
      <div className="rounded-lg border border-border px-3 py-2 text-sm text-muted-foreground">
        No inherited access: everyone who can read a project holds a role on it.
      </div>
    );
  }

  const revoke = async (targets: InheritedAccessEntry[]) => {
    setBusy(true);
    setError(null);
    const result = await revokeInheritedAccess(
      orgSlug,
      targets.map((entry) => entry.membership_id)
    );
    setBusy(false);
    setConfirming(null);
    if (!result.ok) {
      setError(result.error);
      return;
    }
    query.refetch();
  };

  return (
    <div className="space-y-3 rounded-lg border border-border p-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="text-sm font-semibold text-foreground">Inherited access</h3>
          <p className="max-w-prose text-xs text-muted-foreground">
            These people can read projects without holding any role on them — their organization role
            still carries the historic inherited read. Revoking it leaves everything else they can do
            untouched; they keep access to any project where they hold a role.
          </p>
        </div>
        <Button variant="secondary" disabled={busy} onClick={() => setConfirming(entries)}>
          Revoke all
        </Button>
      </div>

      {error && (
        <div role="alert" className="rounded-lg border border-error/30 bg-error/10 px-3 py-2 text-sm text-error">
          {error}
        </div>
      )}

      <div className="overflow-x-auto rounded-lg border border-border">
        <table className="w-full text-sm">
          <thead className="bg-muted text-left text-muted-foreground">
            <tr>
              <th className="px-4 py-2 font-medium">User</th>
              <th className="px-4 py-2 font-medium">Organization role</th>
              <th className="px-4 py-2 font-medium">Reaches without a role</th>
              <th className="px-4 py-2 text-right font-medium">Action</th>
            </tr>
          </thead>
          <tbody>
            {entries.map((entry) => (
              <tr key={entry.membership_id} className="border-t border-border">
                <td className="px-4 py-2">
                  <div className="font-medium text-foreground">{entry.username}</div>
                  <div className="text-muted-foreground">{entry.email}</div>
                </td>
                <td className="px-4 py-2">
                  <StatusPill tone="neutral">{entry.role_label}</StatusPill>
                </td>
                <td className="px-4 py-2 text-muted-foreground">
                  {entry.projects.map((project) => project.name).join(", ")}
                </td>
                <td className="px-4 py-2 text-right">
                  <Button variant="ghost" disabled={busy} onClick={() => setConfirming([entry])}>
                    Revoke
                  </Button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <Dialog
        open={confirming !== null}
        onOpenChange={(open) => !open && setConfirming(null)}
        title="Revoke inherited access?"
      >
        <p className="text-sm text-muted-foreground">
          {confirming?.length === 1
            ? `${confirming[0].username} will no longer see projects where they hold no role.`
            : `${confirming?.length ?? 0} people will no longer see projects where they hold no role.`}{" "}
          Owners and admins of the organization are never affected.
        </p>
        <div className="mt-4 flex justify-end gap-2">
          <Button variant="secondary" onClick={() => setConfirming(null)}>
            Cancel
          </Button>
          <Button variant="destructive" disabled={busy} onClick={() => confirming && revoke(confirming)}>
            {busy ? "Revoking…" : "Revoke"}
          </Button>
        </div>
      </Dialog>
    </div>
  );
}

const SOURCE_TONES: Record<AccessReviewRow["source"], "neutral" | "warning"> = {
  role: "neutral",
  organization: "neutral",
  inherited: "warning",
  unknown: "warning",
};

function ReviewTable({ orgSlug }: { orgSlug: string }) {
  const query = useAccessReview(orgSlug);
  const [search, setSearch] = useState("");
  const [source, setSource] = useState("all");

  const rows = useMemo(() => {
    const needle = search.trim().toLowerCase();
    return (query.data ?? []).filter((row) => {
      if (source !== "all" && row.source !== source) return false;
      if (!needle) return true;
      return (
        row.user.toLowerCase().includes(needle) ||
        row.email.toLowerCase().includes(needle) ||
        row.target.toLowerCase().includes(needle) ||
        row.module.toLowerCase().includes(needle)
      );
    });
  }, [query.data, search, source]);

  if (query.isLoading) return <p className="text-sm text-muted-foreground">Loading the access review…</p>;
  if (query.isError) return <p className="text-sm text-error">Could not load the access review.</p>;

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-end gap-3">
        <div className="min-w-0 flex-1">
          <h3 className="text-sm font-semibold text-foreground">Access review</h3>
          <p className="text-xs text-muted-foreground">
            One row per person, target and module. {rows.length} of {(query.data ?? []).length} rows shown.
          </p>
        </div>
        <Input
          className="w-56"
          placeholder="Filter by user, target, module…"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          aria-label="Filter the access review"
        />
        <Select className="w-auto" value={source} onChange={(e) => setSource(e.target.value)} aria-label="Source">
          <option value="all">Every source</option>
          <option value="role">Granted by a role</option>
          <option value="organization">Organization level</option>
          <option value="inherited">Inherited (nobody granted it)</option>
        </Select>
        {/* A plain link, not a fetch: the CSV is an attachment and the browser
            already knows how to save one. It goes to the BFF route, which
            forwards the call with the session's JWT (the browser can't reach
            the API's /api/v1/ itself). */}
        <a
          href={`/api/organizations/${encodeURIComponent(orgSlug)}/access-review/export`}
          className="rounded-lg border border-border px-3 py-2 text-sm font-medium text-foreground hover:bg-border"
        >
          Download CSV
        </a>
      </div>

      <div className="max-h-[60vh] overflow-auto rounded-lg border border-border">
        <table className="w-full text-sm">
          <thead className="sticky top-0 bg-muted text-left text-muted-foreground">
            <tr>
              <th className="px-4 py-2 font-medium">User</th>
              <th className="px-4 py-2 font-medium">Target</th>
              <th className="px-4 py-2 font-medium">Roles</th>
              <th className="px-4 py-2 font-medium">Module</th>
              <th className="px-4 py-2 font-medium">Permissions</th>
              <th className="px-4 py-2 font-medium">Source</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row, index) => (
              <tr key={`${row.user}-${row.scope}-${row.target}-${row.module}-${index}`} className="border-t border-border">
                <td className="px-4 py-1.5 text-foreground">{row.user}</td>
                <td className="px-4 py-1.5 text-muted-foreground">{row.target}</td>
                <td className="px-4 py-1.5 text-muted-foreground">{row.roles || "—"}</td>
                <td className="px-4 py-1.5 text-muted-foreground">{row.module}</td>
                <td className="px-4 py-1.5 text-muted-foreground">{row.actions}</td>
                <td className="px-4 py-1.5">
                  <StatusPill tone={SOURCE_TONES[row.source]}>{row.source}</StatusPill>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
