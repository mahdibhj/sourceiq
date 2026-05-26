"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { StatusPill } from "@/components/ui/status-pill";
import { useOrganizationRoleProfiles } from "@/hooks/usePermissions";
import { inviteMember, removeMember, updateMemberRole } from "@/lib/actions/organizations";
import { type RoleOption, fromRoleOptionKey, toRoleOptionKey, toRoleOptions } from "@/lib/utils/role-options";
import type { OrganizationMember, OrganizationRole } from "@/types/organization";

// Same one-select-two-columns translation as the project members table; see
// lib/utils/role-options for why the two columns are not two controls.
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
  members,
  canManage,
}: {
  orgSlug: string;
  members: OrganizationMember[];
  canManage: boolean;
}) {
  const router = useRouter();
  const [inviteOpen, setInviteOpen] = useState(false);
  const profilesQuery = useOrganizationRoleProfiles(orgSlug);
  const roleOptions = toRoleOptions(profilesQuery.data ?? [], "organization");

  return (
    <div className="space-y-4">
      <div className="flex justify-end">{canManage && <Button onClick={() => setInviteOpen(true)}>Invite member</Button>}</div>

      <div className="overflow-x-auto rounded-lg border border-border">
        <table className="w-full text-sm">
          <thead className="bg-muted text-left text-muted-foreground">
            <tr>
              <th className="px-4 py-2 font-medium">User</th>
              <th className="px-4 py-2 font-medium">Role</th>
              <th className="px-4 py-2 font-medium">Joined</th>
              {canManage && <th className="px-4 py-2 font-medium text-right">Actions</th>}
            </tr>
          </thead>
          <tbody>
            {members.map((member) => (
              <MemberRow
                key={member.id}
                orgSlug={orgSlug}
                member={member}
                canManage={canManage}
                roleOptions={roleOptions}
                onChanged={() => router.refresh()}
              />
            ))}
          </tbody>
        </table>
      </div>

      <InviteMemberDialog
        open={inviteOpen}
        onOpenChange={setInviteOpen}
        orgSlug={orgSlug}
        roleOptions={roleOptions}
        onInvited={() => router.refresh()}
      />
    </div>
  );
}

function MemberRow({
  orgSlug,
  member,
  canManage,
  roleOptions,
  onChanged,
}: {
  orgSlug: string;
  member: OrganizationMember;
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
    const result = await updateMemberRole(orgSlug, member.id, {
      role: role as OrganizationRole,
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
    const result = await removeMember(orgSlug, member.id);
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
            <p className="text-sm text-muted-foreground">{member.user.username} will lose access to this organization.</p>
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

function InviteMemberDialog({
  open,
  onOpenChange,
  orgSlug,
  roleOptions,
  onInvited,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  orgSlug: string;
  roleOptions: RoleOption[];
  onInvited: () => void;
}) {
  const [email, setEmail] = useState("");
  const [roleKey, setRoleKey] = useState("member");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitting(true);
    setError(null);
    const { role, role_profile } = fromRoleOptionKey(roleKey, "member");
    const result = await inviteMember(orgSlug, {
      email,
      role: role as OrganizationRole,
      role_profile,
    });
    setSubmitting(false);
    if (!result.ok) {
      setError(result.error);
      return;
    }
    setEmail("");
    setRoleKey("member");
    onOpenChange(false);
    onInvited();
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange} title="Invite member">
      <form onSubmit={handleSubmit} className="space-y-4" noValidate>
        {error && (
          <div role="alert" className="rounded-lg border border-error/30 bg-error/10 px-3 py-2 text-sm text-error">
            {error}
          </div>
        )}
        <div className="space-y-1">
          <label htmlFor="invite-email" className="text-sm font-medium text-foreground">
            Email
          </label>
          <Input id="invite-email" type="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
        </div>
        <div className="space-y-1">
          <label htmlFor="invite-role" className="text-sm font-medium text-foreground">
            Role
          </label>
          <RoleSelect id="invite-role" options={roleOptions} value={roleKey} onChange={setRoleKey} />
        </div>
        <div className="flex justify-end gap-2 pt-2">
          <Button type="button" variant="secondary" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button type="submit" disabled={submitting}>
            {submitting ? "Inviting…" : "Invite"}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
