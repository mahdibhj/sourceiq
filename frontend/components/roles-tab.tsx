"use client";

import { useEffect, useMemo, useState } from "react";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { StatusPill } from "@/components/ui/status-pill";
import {
  useAuthzCatalog,
  useOrganizationRoleProfiles,
  useProjectRoleProfiles,
} from "@/hooks/usePermissions";
import {
  deleteOrganizationRoleProfile,
  deleteProjectRoleProfile,
  duplicateOrganizationRoleProfile,
  duplicateProjectRoleProfile,
  updateOrganizationRoleProfile,
  updateProjectRoleProfile,
} from "@/lib/actions/authz";
import type { AuthzAction, AuthzModule, PermissionGrid, RoleProfile } from "@/types/authz";
import { RecommendedRolesBanner } from "@/components/recommended-roles-banner";

/**
 * The Roles screen — one row per module, one column per verb.
 *
 * Platform templates are shown read-only with a Duplicate button rather than
 * hidden: an administrator needs to see what `Architect` actually grants
 * before deciding whether they want something narrower. Building a grid from
 * nothing is never offered (ROLES_AND_PERMISSIONS.md) — every custom role
 * starts as a copy, which is what makes this a thirty-second task.
 */
export function RolesTab({
  orgSlug,
  projectId,
  canManage,
}: {
  orgSlug: string;
  /** Given: administers the roles that exist only inside that project (the
      answer of ROLES_AND_PERMISSIONS.md to "give this person one more
      module, just here"). Omitted: administers the organization's. */
  projectId?: number;
  canManage: boolean;
}) {
  const isProjectScope = projectId !== undefined;
  // Both hooks are called unconditionally — `enabled` decides which one
  // actually fetches, so the rules of hooks hold.
  const orgProfilesQuery = useOrganizationRoleProfiles(isProjectScope ? undefined : orgSlug);
  const projectProfilesQuery = useProjectRoleProfiles(projectId);
  const profilesQuery = isProjectScope ? projectProfilesQuery : orgProfilesQuery;
  const catalogQuery = useAuthzCatalog();
  const [selectedId, setSelectedId] = useState<number | null>(null);

  const profiles = useMemo(() => profilesQuery.data ?? [], [profilesQuery.data]);
  const selected = profiles.find((profile) => profile.id === selectedId) ?? profiles[0] ?? null;

  useEffect(() => {
    if (selectedId === null && profiles.length > 0) setSelectedId(profiles[0].id);
  }, [profiles, selectedId]);

  if (profilesQuery.isLoading || catalogQuery.isLoading) {
    return <p className="text-sm text-muted-foreground">Loading roles…</p>;
  }
  if (profilesQuery.isError || catalogQuery.isError) {
    return <p className="text-sm text-error">Could not load roles.</p>;
  }

  const templates = profiles.filter((profile) => profile.is_builtin);
  const custom = profiles.filter((profile) => !profile.is_builtin);

  return (
    <div className="space-y-4">
      {/* Organization scope only: moving to the recommended grids is an
          organization-wide decision, not something to apply project by project. */}
      {!isProjectScope && (
        <RecommendedRolesBanner
          orgSlug={orgSlug}
          canManage={canManage}
          onApplied={() => profilesQuery.refetch()}
        />
      )}
      <div className="flex flex-col gap-6 lg:flex-row">
      <div className="w-full shrink-0 space-y-4 lg:w-64">
        <RoleList
          title="Platform templates"
          hint="Read-only. Duplicate one to make it yours."
          profiles={templates}
          selectedId={selected?.id ?? null}
          onSelect={setSelectedId}
        />
        <RoleList
          title={isProjectScope ? "Available here" : "Custom roles"}
          hint={
            custom.length === 0
              ? "None yet."
              : isProjectScope
                ? "This project's own roles, plus the organization's (read-only here)."
                : undefined
          }
          profiles={custom}
          selectedId={selected?.id ?? null}
          onSelect={setSelectedId}
        />
      </div>

      <div className="min-w-0 flex-1">
        {selected ? (
          <RoleEditor
            key={selected.id}
            orgSlug={orgSlug}
            projectId={projectId}
            profile={selected}
            canManage={canManage}
            catalog={catalogQuery.data!}
            onChanged={(nextId) => {
              setSelectedId(nextId);
              profilesQuery.refetch();
            }}
          />
        ) : null}
      </div>
      </div>
    </div>
  );
}

function RoleList({
  title,
  hint,
  profiles,
  selectedId,
  onSelect,
}: {
  title: string;
  hint?: string;
  profiles: RoleProfile[];
  selectedId: number | null;
  onSelect: (id: number) => void;
}) {
  return (
    <div>
      <p className="px-1 pb-1 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
        {title}
      </p>
      {hint && <p className="px-1 pb-2 text-xs text-muted-foreground">{hint}</p>}
      <ul className="space-y-0.5">
        {profiles.map((profile) => (
          <li key={profile.id}>
            <button
              type="button"
              onClick={() => onSelect(profile.id)}
              className={`flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-2 text-left text-sm transition-colors ${
                selectedId === profile.id
                  ? "bg-primary/10 font-semibold text-primary"
                  : "text-muted-foreground hover:bg-border hover:text-foreground"
              }`}
            >
              <span className="truncate">{profile.name}</span>
              <span className="shrink-0 text-[10px] uppercase tracking-wide opacity-70">
                {profile.scope === "project" ? "project" : "org"}
              </span>
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

function RoleEditor({
  orgSlug,
  projectId,
  profile,
  canManage,
  catalog,
  onChanged,
}: {
  orgSlug: string;
  projectId?: number;
  profile: RoleProfile;
  canManage: boolean;
  catalog: NonNullable<ReturnType<typeof useAuthzCatalog>["data"]>;
  onChanged: (selectId: number) => void;
}) {
  const [grid, setGrid] = useState<PermissionGrid>(profile.grid);
  const [projectAccess, setProjectAccess] = useState(profile.project_access);
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [duplicateOpen, setDuplicateOpen] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);

  const editable = profile.editable && canManage;
  const modules = catalog.modules[profile.scope];

  const toggle = (module: AuthzModule, action: AuthzAction) => {
    setDirty(true);
    setGrid((current) => {
      const next = new Set(current[module] ?? []);
      if (next.has(action)) {
        next.delete(action);
      } else {
        next.add(action);
      }
      // The implications of §D-3 are applied server-side on save; mirroring
      // them here is only so the boxes look right before the round trip.
      const raise = (from: AuthzAction, implied: AuthzAction) => {
        if (next.has(from)) next.add(implied);
      };
      raise("manage", "edit");
      raise("edit", "view");
      raise("run", "view");
      raise("approve", "view");
      return { ...current, [module]: [...next] };
    });
  };

  const save = async () => {
    setBusy(true);
    setError(null);
    const payload = {
      grid,
      ...(profile.scope === "organization" ? { project_access: projectAccess } : {}),
    };
    const result =
      projectId === undefined
        ? await updateOrganizationRoleProfile(orgSlug, profile.id, payload)
        : await updateProjectRoleProfile(orgSlug, projectId, profile.id, payload);
    setBusy(false);
    if (!result.ok) {
      setError(result.error);
      return;
    }
    setDirty(false);
    onChanged(profile.id);
  };

  const remove = async () => {
    setBusy(true);
    setError(null);
    const result =
      projectId === undefined
        ? await deleteOrganizationRoleProfile(orgSlug, profile.id)
        : await deleteProjectRoleProfile(orgSlug, projectId, profile.id);
    setBusy(false);
    setConfirmDelete(false);
    if (!result.ok) {
      setError(result.error);
      return;
    }
    onChanged(profile.id);
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <h2 className="text-base font-semibold text-foreground">{profile.name}</h2>
            {profile.is_builtin && <StatusPill tone="neutral">Template</StatusPill>}
            {profile.assignment_count > 0 && (
              <StatusPill tone="neutral">
                {profile.assignment_count} {profile.assignment_count === 1 ? "holder" : "holders"}
              </StatusPill>
            )}
          </div>
          {profile.description && (
            <p className="mt-1 max-w-prose text-sm text-muted-foreground">{profile.description}</p>
          )}
        </div>
        <div className="flex shrink-0 gap-2">
          {canManage && <Button variant="secondary" onClick={() => setDuplicateOpen(true)}>Duplicate</Button>}
          {editable && (
            <Button variant="ghost" onClick={() => setConfirmDelete(true)} disabled={busy}>
              Delete
            </Button>
          )}
          {editable && (
            <Button onClick={save} disabled={busy || !dirty}>
              {busy ? "Saving…" : "Save"}
            </Button>
          )}
        </div>
      </div>

      {error && (
        <div role="alert" className="rounded-lg border border-error/30 bg-error/10 px-3 py-2 text-sm text-error">
          {error}
        </div>
      )}

      {profile.is_builtin && (
        <p className="rounded-lg border border-border bg-muted px-3 py-2 text-sm text-muted-foreground">
          Platform templates are the same in every organization, so they cannot be edited. Duplicate this
          one to get a copy you can change.
        </p>
      )}

      {!profile.is_builtin && !profile.editable && (
        <p className="rounded-lg border border-border bg-muted px-3 py-2 text-sm text-muted-foreground">
          This role belongs to the organization, not to this project — it is listed here because it
          can be assigned here. Editing it would change it for every other project too. Duplicate it
          to get a copy that lives in this project only.
        </p>
      )}

      {profile.scope === "organization" && (
        <div className="flex flex-wrap items-center gap-3 rounded-lg border border-border px-3 py-2">
          <div className="min-w-0">
            <p className="text-sm font-medium text-foreground">Access to projects</p>
            <p className="text-xs text-muted-foreground">
              What this organization role grants on every project, before any project role is given.
            </p>
          </div>
          <Select
            className="ml-auto w-auto"
            value={projectAccess}
            disabled={!editable}
            onChange={(e) => {
              setProjectAccess(e.target.value as RoleProfile["project_access"]);
              setDirty(true);
            }}
          >
            <option value="none">None — an explicit project role is required</option>
            <option value="view">Read-only on every project</option>
            <option value="full">Full access on every project</option>
          </Select>
        </div>
      )}

      <div className="overflow-x-auto rounded-lg border border-border">
        <table className="w-full text-sm">
          <thead className="bg-muted text-left text-muted-foreground">
            <tr>
              <th className="px-4 py-2 font-medium">Module</th>
              {catalog.actions.map((action) => (
                <th key={action.value} className="px-3 py-2 text-center font-medium">
                  {action.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {modules.map((module) => (
              <tr key={module.value} className="border-t border-border">
                <td className="px-4 py-2 font-medium text-foreground">{module.label}</td>
                {catalog.actions.map((action) => (
                  <td key={action.value} className="px-3 py-2 text-center">
                    <Checkbox
                      aria-label={`${module.label} — ${action.label}`}
                      checked={Boolean(grid[module.value]?.includes(action.value))}
                      disabled={!editable}
                      onChange={() => toggle(module.value, action.value)}
                    />
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <DuplicateDialog
        open={duplicateOpen}
        onOpenChange={setDuplicateOpen}
        orgSlug={orgSlug}
        projectId={projectId}
        source={profile}
        onCreated={(id) => onChanged(id)}
      />

      <Dialog open={confirmDelete} onOpenChange={setConfirmDelete} title="Delete this role?">
        <p className="text-sm text-muted-foreground">
          {profile.assignment_count > 0
            ? `${profile.assignment_count} assignment(s) still use it — reassign them first.`
            : "Nobody holds this role, so nothing will lose access."}
        </p>
        <div className="mt-4 flex justify-end gap-2">
          <Button variant="secondary" onClick={() => setConfirmDelete(false)}>
            Cancel
          </Button>
          <Button variant="destructive" onClick={remove} disabled={busy}>
            Delete
          </Button>
        </div>
      </Dialog>
    </div>
  );
}

function DuplicateDialog({
  open,
  onOpenChange,
  orgSlug,
  projectId,
  source,
  onCreated,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  orgSlug: string;
  projectId?: number;
  source: RoleProfile;
  onCreated: (id: number) => void;
}) {
  const [name, setName] = useState(`${source.name} (copy)`);
  const [code, setCode] = useState(`${source.code}_copy`);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    const payload = { clone_from: source.id, code, name };
    const result =
      projectId === undefined
        ? await duplicateOrganizationRoleProfile(orgSlug, payload)
        : await duplicateProjectRoleProfile(orgSlug, projectId, payload);
    setBusy(false);
    if (!result.ok) {
      setError(result.error);
      return;
    }
    onOpenChange(false);
    onCreated(result.data.id);
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange} title={`Duplicate “${source.name}”`}>
      <form onSubmit={submit} className="space-y-4" noValidate>
        {error && (
          <div role="alert" className="rounded-lg border border-error/30 bg-error/10 px-3 py-2 text-sm text-error">
            {error}
          </div>
        )}
        <p className="text-sm text-muted-foreground">
          The copy starts with exactly the same permissions. Adjust them afterwards.
          {projectId !== undefined && " It will exist only inside this project."}
        </p>
        <div className="space-y-1">
          <label htmlFor="role-name" className="text-sm font-medium text-foreground">
            Name
          </label>
          <Input id="role-name" required value={name} onChange={(e) => setName(e.target.value)} />
        </div>
        <div className="space-y-1">
          <label htmlFor="role-code" className="text-sm font-medium text-foreground">
            Code
          </label>
          <Input id="role-code" required value={code} onChange={(e) => setCode(e.target.value)} />
        </div>
        <div className="flex justify-end gap-2 pt-2">
          <Button type="button" variant="secondary" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button type="submit" disabled={busy}>
            {busy ? "Creating…" : "Duplicate"}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
