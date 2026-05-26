import type { RoleProfile } from "@/types/authz";

/**
 * Turning the assignable role profiles into `<option>`s, and back.
 *
 * An assignment carries two columns — the legacy `role` string and an optional
 * `role_profile`. Presenting that as two controls would ask the user to
 * understand a migration detail, so the UI shows **one** list and this module
 * owns the translation.
 *
 * Which column a given option writes is decided by the API, through
 * `legacy_role`, and **not** by `is_builtin`. That distinction is the whole
 * point: `member_scoped` is a builtin whose code is *not* a valid value of
 * `OrganizationMembership.role`, because it exists precisely to have no legacy
 * counterpart. Assuming "builtin ⇒ address it by code" sent
 * `role="member_scoped"` and the server rightly refused it.
 */

export type RoleOption = {
  /** Stable `<option value>`: the legacy role code, or `profile:<id>`. */
  key: string;
  label: string;
  /** Grouping only — templates are listed before custom roles. */
  isTemplate: boolean;
};

function optionKey(profile: RoleProfile): string {
  return profile.legacy_role ?? `profile:${profile.id}`;
}

export function toRoleOptions(profiles: RoleProfile[], scope: "project" | "organization"): RoleOption[] {
  return profiles
    .filter((profile) => profile.scope === scope)
    .map((profile) => ({
      key: optionKey(profile),
      label: profile.name,
      isTemplate: profile.is_builtin,
    }));
}

export function fromRoleOptionKey(
  key: string,
  fallbackRole: string
): { role: string; role_profile: number | null } {
  if (key.startsWith("profile:")) {
    // The profile governs; `role` stays a valid, meaningful base value —
    // the last-owner guards on both assignment models still read it.
    return { role: fallbackRole, role_profile: Number(key.slice("profile:".length)) };
  }
  return { role: key, role_profile: null };
}

/**
 * Which option is currently selected for an existing assignment.
 *
 * Resolved against the option list rather than reconstructed, so an assignment
 * pointing at a builtin *by id* still lights up that builtin's row — the two
 * ways of naming the same profile converge here instead of silently showing an
 * empty select.
 */
export function toRoleOptionKey(
  member: { role: string; role_profile: number | null },
  options: RoleOption[] = []
): string {
  if (member.role_profile !== null) {
    const byId = `profile:${member.role_profile}`;
    if (options.some((option) => option.key === byId)) return byId;
    // The assignment names a builtin by id, and that builtin is offered by its
    // legacy code — fall through to matching on the role below.
  }
  const byRole = options.find((option) => option.key === member.role);
  return byRole ? byRole.key : member.role;
}
