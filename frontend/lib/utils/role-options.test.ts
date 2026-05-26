import { describe, expect, it } from "vitest";
import { fromRoleOptionKey, toRoleOptionKey, toRoleOptions } from "@/lib/utils/role-options";
import type { RoleProfile } from "@/types/authz";

function profile(overrides: Partial<RoleProfile>): RoleProfile {
  return {
    id: 1,
    code: "architect",
    name: "Architect",
    description: "",
    scope: "project",
    project_access: "none",
    is_builtin: true,
    is_system: false,
    legacy_role: "architect",
    cloned_from: null,
    grid: {},
    assignment_count: 0,
    editable: false,
    created_at: "",
    updated_at: "",
    ...overrides,
  };
}

describe("role options", () => {
  it("keeps only the profiles assignable at the given scope", () => {
    const options = toRoleOptions(
      [
        profile({ id: 1 }),
        profile({ id: 2, scope: "organization", code: "member", name: "Member", legacy_role: "member" }),
      ],
      "project"
    );
    expect(options.map((option) => option.key)).toEqual(["architect"]);
  });

  it("addresses a builtin with no legacy counterpart by id, not by code", () => {
    // The regression: `member_scoped` is a builtin, but "member_scoped" is not
    // a value of OrganizationMembership.role — assigning it by code answered
    // `"member_scoped" is not a valid choice`.
    const scoped = profile({
      id: 9,
      scope: "organization",
      code: "member_scoped",
      name: "Member",
      legacy_role: null,
    });
    const [option] = toRoleOptions([scoped], "organization");
    expect(option.key).toBe("profile:9");
    expect(fromRoleOptionKey(option.key, "member")).toEqual({ role: "member", role_profile: 9 });
  });

  it("lights up a builtin referenced by id when it is offered by its code", () => {
    const options = toRoleOptions([profile({ id: 1 })], "project");
    // The assignment names the builtin by id; the option list names it
    // "architect". They must converge rather than leave the select blank.
    expect(toRoleOptionKey({ role: "architect", role_profile: 1 }, options)).toBe("architect");
  });

  it("addresses a template by its code and a custom role by its id", () => {
    const options = toRoleOptions(
      [
        profile({ id: 1 }),
        profile({ id: 7, code: "kpi_only", name: "KPI only", is_builtin: false, legacy_role: null }),
      ],
      "project"
    );
    expect(options).toEqual([
      { key: "architect", label: "Architect", isTemplate: true },
      { key: "profile:7", label: "KPI only", isTemplate: false },
    ]);
  });

  it("maps a template back to the legacy role column, with no profile", () => {
    expect(fromRoleOptionKey("architect", "viewer")).toEqual({ role: "architect", role_profile: null });
  });

  it("maps a custom role to the profile column, keeping a base role as a label", () => {
    expect(fromRoleOptionKey("profile:7", "viewer")).toEqual({ role: "viewer", role_profile: 7 });
  });

  it("round-trips an existing assignment", () => {
    const options = toRoleOptions(
      [
        profile({ id: 1 }),
        profile({ id: 7, code: "kpi_only", name: "KPI only", is_builtin: false, legacy_role: null }),
      ],
      "project"
    );
    expect(toRoleOptionKey({ role: "architect", role_profile: null }, options)).toBe("architect");
    expect(toRoleOptionKey({ role: "viewer", role_profile: 7 }, options)).toBe("profile:7");
    expect(fromRoleOptionKey(toRoleOptionKey({ role: "viewer", role_profile: 7 }, options), "viewer")).toEqual({
      role: "viewer",
      role_profile: 7,
    });
  });
});
