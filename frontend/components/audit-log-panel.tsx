"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { StatusPill } from "@/components/ui/status-pill";
import { useAuditLog } from "@/hooks/usePermissions";
import type { AuditEvent } from "@/types/authz";

/**
 * The security trail, read at last.
 *
 * Until this panel existed, `apps/audit` only wrote: events were recorded and
 * nobody could look at them without a database session, which voids half the
 * point of recording them.
 *
 * Deliberately plain — no editing, no deleting, no bulk actions. An audit
 * trail an administrator can act on from the screen is not one.
 */
const DANGEROUS: Record<string, "warning" | "error"> = {
  "authz.denied": "warning",
  "superuser.access": "error",
};

function summarise(event: AuditEvent): string {
  const meta = event.metadata ?? {};
  switch (event.event) {
    case "authz.denied":
      return `tried to ${meta.action ?? "?"} on ${meta.module ?? "?"}`;
    case "superuser.access":
      return `${meta.method ?? ""} ${meta.path ?? ""}`.trim();
    case "role_profile.updated":
      return meta.change === "applied_recommended"
        ? `applied the recommended grid to “${meta.code}” (${meta.moved_assignments} moved)`
        : `changed the grid of “${meta.code}”`;
    case "role_profile.created":
      return meta.cloned_from ? `duplicated “${meta.cloned_from}” as “${meta.code}”` : `created “${meta.code}”`;
    case "role_profile.deleted":
      return `deleted “${meta.code}”`;
    case "project_role.granted":
      return meta.role_before
        ? `role ${meta.role_before} → ${meta.role}`
        : `granted the role ${meta.role}`;
    case "project_role.revoked":
      return `revoked the role ${meta.role}`;
    case "org_membership.changed":
      return meta.change === "inherited_read_revoked"
        ? "inherited read revoked"
        : `membership ${meta.change} (${meta.role})`;
    default:
      return "";
  }
}

export function AuditLogPanel({ orgSlug }: { orgSlug: string }) {
  const [event, setEvent] = useState("");
  const [actor, setActor] = useState("");
  const query = useAuditLog(orgSlug, { event, actor });

  if (query.isLoading) return <p className="text-sm text-muted-foreground">Loading the audit trail…</p>;
  if (query.isError) return <p className="text-sm text-error">Could not load the audit trail.</p>;

  const rows = query.data?.results ?? [];
  const kinds = query.data?.events ?? [];

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-end gap-3">
        <div className="min-w-0 flex-1">
          <h3 className="text-sm font-semibold text-foreground">Audit trail</h3>
          <p className="text-xs text-muted-foreground">
            Every change to who can do what, and every refusal. Append-only — nothing here can be
            edited or deleted, including from the Django admin.
          </p>
        </div>
        <Input
          className="w-48"
          placeholder="Filter by actor…"
          value={actor}
          onChange={(e) => setActor(e.target.value)}
          aria-label="Filter by actor"
        />
        <Select
          className="w-auto"
          value={event}
          onChange={(e) => setEvent(e.target.value)}
          aria-label="Event kind"
        >
          <option value="">Every event</option>
          {/* Only the kinds actually present here, so the filter never offers
              an option that returns nothing. */}
          {kinds.map((kind) => (
            <option key={kind} value={kind}>
              {kind}
            </option>
          ))}
        </Select>
        {(event || actor) && (
          <Button
            variant="ghost"
            onClick={() => {
              setEvent("");
              setActor("");
            }}
          >
            Clear
          </Button>
        )}
      </div>

      {rows.length === 0 ? (
        <p className="rounded-lg border border-border px-3 py-2 text-sm text-muted-foreground">
          Nothing recorded yet for these filters.
        </p>
      ) : (
        <div className="max-h-[60vh] overflow-auto rounded-lg border border-border">
          <table className="w-full text-sm">
            <thead className="sticky top-0 bg-muted text-left text-muted-foreground">
              <tr>
                <th className="px-4 py-2 font-medium">When</th>
                <th className="px-4 py-2 font-medium">Event</th>
                <th className="px-4 py-2 font-medium">Actor</th>
                <th className="px-4 py-2 font-medium">Target</th>
                <th className="px-4 py-2 font-medium">What happened</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.id} className="border-t border-border">
                  <td className="whitespace-nowrap px-4 py-1.5 text-muted-foreground">
                    {new Date(row.created_at).toLocaleString()}
                  </td>
                  <td className="px-4 py-1.5">
                    <StatusPill tone={DANGEROUS[row.event] ?? "neutral"}>{row.event}</StatusPill>
                  </td>
                  <td className="px-4 py-1.5 text-foreground">{row.actor_label || "—"}</td>
                  <td className="px-4 py-1.5 text-muted-foreground">
                    {row.target_label || row.project_name || "—"}
                  </td>
                  <td className="px-4 py-1.5 text-muted-foreground">{summarise(row)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {query.data && query.data.count > rows.length && (
        <p className="text-xs text-muted-foreground">
          Showing the {rows.length} most recent of {query.data.count} events.
        </p>
      )}
    </div>
  );
}
