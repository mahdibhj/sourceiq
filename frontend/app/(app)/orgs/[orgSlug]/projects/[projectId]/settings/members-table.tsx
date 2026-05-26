"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { StatusPill } from "@/components/ui/status-pill";
import { SortableTh, sortRows, useTableSort } from "@/components/ui/table-sort";
import { useProjectRoleProfiles } from "@/hooks/usePermissions";
import { addProjectMember, removeProjectMember, updateProjectMemberRole } from "@/lib/actions/projects";
import { type RoleOption, fromRoleOptionKey, toRoleOptionKey, toRoleOptions } from "@/lib/utils/role-options";
import type { ProjectMember, ProjectRole } from "@/types/project";

// The role list is no longer a constant: it is whatever this project can be
// given — the platform templates plus the organization's and the project's own
// custom roles. See lib/utils/role-options for the one-select-two-columns
// translation.
function RoleSelect({
  options,
  value,
  disabled,
  onChange,
  id,
}: {
  options: RoleOption[];
  value: string;
  disabled?: boolean;
  onChange: (key: string) => void;
  id?: string;
}) {
  const templates = options.filter((option) => option.isTemplate);
  const custom = options.filter((option) => !option.isTemplate);
  return (
    <Select id={id} className="w-auto" value={value} disabled={disabled} onChange={(e) => onChange(e.target.value)}>
      {templates.map((option) => (
        <option key={option.key} value={option.key}>
          {option.label}
        </option>
      ))}
      {custom.length > 0 && (
        <optgroup label="Custom roles">
          {custom.map((option) => (
            <option key={option.key} value={option.key}>
              {option.label}
            </option>
          ))}
        </optgroup>
      )}
    </Select>
  );
}

export function MembersTable({
  orgSlug,
  projectId,
  members,
  canManage,
}: {
  orgSlug: string;
  projectId: number;
  members: ProjectMember[];
  canManage: boolean;
}) {
  const router = useRouter();
  const [inviteOpen, setInviteOpen] = useState(false);
  const profilesQuery = useProjectRoleProfiles(projectId);
  const roleOptions = toRoleOptions(profilesQuery.data ?? [], "project");
  const { sort, toggleSort } = useTableSort<"user" | "role" | "created_at">();

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between gap-3">
        <p className="text-xs text-muted-foreground">
          The same person can hold several roles here — their permissions are the union of all of them.
        </p>
        {canManage && <Button onClick={() => setInviteOpen(true)}>Add member</Button>}
      </div>

      <div className="overflow-x-auto rounded-lg border border-border">
        <table className="w-full text-sm">
          <thead className="bg-muted text-left text-muted-foreground">
            <tr>
              <SortableTh sortKey="user" sort={sort} onToggle={toggleSort} className="px-4 py-2 font-medium">
                User
              </SortableTh>
              <SortableTh sortKey="role" sort={sort} onToggle={toggleSort} className="px-4 py-2 font-medium">
                Role
              </SortableTh>
              <SortableTh sortKey="created_at" sort={sort} onToggle={toggleSort} className="px-4 py-2 font-medium">
                Added
              </SortableTh>
              {canManage && <th className="px-4 py-2 font-medium text-right">Actions</th>}
            </tr>
          </thead>
          <tbody>
            {sortRows(members, sort, {
              user: (m) => m.user.username,
              role: (m) => m.role_label,
              created_at: (m) => m.created_at,
            }).map((member) => (
              <MemberRow
                key={member.id}
                orgSlug={orgSlug}
                projectId={projectId}
                member={member}
                canManage={canManage}
                roleOptions={roleOptions}
                onChanged={() => router.refresh()}
              />
            ))}
          </tbody>
        </table>
      </div>

      <AddMemberDialog
        open={inviteOpen}
        onOpenChange={setInviteOpen}
        orgSlug={orgSlug}
        projectId={projectId}
        roleOptions={roleOptions}
        onAdded={() => router.refresh()}
      />
    </div>
  );
}

function MemberRow({
  orgSlug,
  projectId,
  member,
  canManage,
  roleOptions,
  onChanged,
}: {
  orgSlug: string;
  projectId: number;
  member: ProjectMember;
  canManage: boolean;
  roleOptions: RoleOption[];
  onChanged: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confirmRemove, setConfirmRemove] = useState(false);

  const handleRoleChange = async (key: string) => {
    setBusy(true);
    setError(null);
    const { role, role_profile } = fromRoleOptionKey(key, member.role);
    const result = await updateProjectMemberRole(orgSlug, projectId, member.id, {
      role: role as ProjectRole,
      role_profile,
    });
    setBusy(false);
    if (!result.ok) {
      setError(result.error);
      return;
    }
    onChanged();
  };

  const handleRemove = async () => {
    setBusy(true);
    const result = await removeProjectMember(orgSlug, projectId, member.id);
    setBusy(false);
    setConfirmRemove(false);
    if (!result.ok) {
      setError(result.error);
      return;
    }
    onChanged();
  };

  return (
    <tr className="border-t border-border">
      <td className="px-4 py-2">
        <div className="font-medium text-foreground">{member.user.username}</div>
        <div className="text-muted-foreground">{member.user.email}</div>
      </td>
      <td className="px-4 py-2">
        {canManage ? (
          <RoleSelect
            options={roleOptions}
            value={toRoleOptionKey(member, roleOptions)}
            disabled={busy}
            onChange={handleRoleChange}
          />
        ) : (
          <StatusPill tone="neutral">{member.role_label}</StatusPill>
        )}
        {error && <p className="mt-1 text-xs text-error">{error}</p>}
      </td>
      <td className="px-4 py-2 text-muted-foreground">{new Date(member.created_at).toLocaleDateString()}</td>
      {canManage && (
        <td className="px-4 py-2 text-right">
          <Button variant="ghost" onClick={() => setConfirmRemove(true)} disabled={busy}>
            Remove
          </Button>
          <Dialog open={confirmRemove} onOpenChange={setConfirmRemove} title="Remove member?">
            <p className="text-sm text-muted-foreground">
              {member.user.username} will lose this role on the project.
            </p>
            <div className="mt-4 flex justify-end gap-2">
              <Button variant="secondary" onClick={() => setConfirmRemove(false)}>
                Cancel
              </Button>
              <Button variant="destructive" onClick={handleRemove} disabled={busy}>
                Remove
              </Button>
            </div>
          </Dialog>
        </td>
      )}
    </tr>
  );
}

function AddMemberDialog({
  open,
  onOpenChange,
  orgSlug,
  projectId,
  roleOptions,
  onAdded,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  orgSlug: string;
  projectId: number;
  roleOptions: RoleOption[];
  onAdded: () => void;
}) {
  const [email, setEmail] = useState("");
  const [roleKey, setRoleKey] = useState("viewer");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitting(true);
    setError(null);
    const { role, role_profile } = fromRoleOptionKey(roleKey, "viewer");
    const result = await addProjectMember(orgSlug, projectId, {
      email,
      role: role as ProjectRole,
      role_profile,
    });
    setSubmitting(false);
    if (!result.ok) {
      setError(result.error);
      return;
    }
    setEmail("");
    setRoleKey("viewer");
    onOpenChange(false);
    onAdded();
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange} title="Add project member">
      <form onSubmit={handleSubmit} className="space-y-4" noValidate>
        {error && (
          <div role="alert" className="rounded-lg border border-error/30 bg-error/10 px-3 py-2 text-sm text-error">
            {error}
          </div>
        )}
        <div className="space-y-1">
          <label htmlFor="member-email" className="text-sm font-medium text-foreground">
            Email
          </label>
          <Input id="member-email" type="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
          <p className="text-xs text-muted-foreground">Must already be a member of the organization.</p>
        </div>
        <div className="space-y-1">
          <label htmlFor="member-role" className="text-sm font-medium text-foreground">
            Role
          </label>
          <RoleSelect id="member-role" options={roleOptions} value={roleKey} onChange={setRoleKey} />
        </div>
        <div className="flex justify-end gap-2 pt-2">
          <Button type="button" variant="secondary" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button type="submit" disabled={submitting}>
            {submitting ? "Adding…" : "Add"}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
