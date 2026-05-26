/**
 * The authorization vocabulary, mirrored from `backend/apps/authz/enums.py`.
 *
 * These are *type* mirrors only. The frontend never re-derives who may do
 * what: it reads a grid the server already resolved and uses it to hide things
 * (ROLES_AND_PERMISSIONS.md). Duplicating the matrix here is how the two
 * sides would silently drift apart over six months.
 */

export const AUTHZ_ACTIONS = ["view", "edit", "run", "approve", "manage"] as const;
export type AuthzAction = (typeof AUTHZ_ACTIONS)[number];

export const PROJECT_MODULES = [
  "dashboard",
  "datasources",
  "catalog",
  "kpis",
  "sqldev",
  "documentation",
  "agents_studio",
  "agents_workspace",
  "project_settings",
] as const;
export type ProjectModule = (typeof PROJECT_MODULES)[number];

export const ORGANIZATION_MODULES = [
  "org_settings",
  "org_members",
  "org_projects",
  "org_billing",
  "org_audit",
] as const;
export type OrganizationModule = (typeof ORGANIZATION_MODULES)[number];

export type AuthzModule = ProjectModule | OrganizationModule;
export type AuthzScope = "project" | "organization";

/** A module absent from the grid means no access at all — there is no deny. */
export type PermissionGrid = Partial<Record<AuthzModule, AuthzAction[]>>;

export type PermissionSource = "role" | "organization" | "superuser";

export type MyPermissions = {
  modules: PermissionGrid;
  roles: string[];
  /** Why the caller has what they have — the answer to "why can I see this?". */
  source: PermissionSource;
};

export type RoleProfile = {
  id: number;
  code: string;
  name: string;
  description: string;
  scope: AuthzScope;
  project_access: "none" | "view" | "full";
  is_builtin: boolean;
  is_system: boolean;
  /** The value to write into the assignment's legacy `role` column, or null
      when this profile has no legacy counterpart and must be addressed by id. */
  legacy_role: string | null;
  cloned_from: number | null;
  grid: PermissionGrid;
  assignment_count: number;
  /** False for platform templates: duplicate them instead of editing. */
  editable: boolean;
  created_at: string;
  updated_at: string;
};

export type ModuleChoice = { value: AuthzModule; label: string };
export type ActionChoice = { value: AuthzAction; label: string };

export type AuthzCatalog = {
  modules: Record<AuthzScope, ModuleChoice[]>;
  actions: ActionChoice[];
};

/**
 * The single read accessor, shared by server components and the hook. Written
 * once so that "can I do X" never gets re-implemented inline with a subtly
 * different answer.
 */
export function can(
  grid: PermissionGrid | undefined | null,
  module: AuthzModule,
  action: AuthzAction
): boolean {
  return Boolean(grid?.[module]?.includes(action));
}

// --- P3: hardening, inherited access, access review -----------------------

export type GridDiff = Record<string, { before: AuthzAction[]; after: AuthzAction[] }>;

export type RecommendedChange = {
  scope: AuthzScope;
  code: string;
  name: string;
  /** How many people this move would affect — the number that decides whether
      an administrator clicks Apply today or reads the diff twice first. */
  assignment_count: number;
  grid_diff: GridDiff;
  project_access: { before: string; after: string } | null;
  grid_after: PermissionGrid;
};

export type RecommendedPlan = {
  changes: RecommendedChange[];
  up_to_date: boolean;
};

export type InheritedAccessEntry = {
  membership_id: number;
  user_id: number;
  username: string;
  email: string;
  role: string;
  role_label: string;
  project_access: string;
  projects: { id: number; name: string }[];
};

export type AccessReviewRow = {
  user: string;
  email: string;
  scope: AuthzScope;
  target: string;
  roles: string;
  module: AuthzModule;
  actions: string;
  /** `inherited` marks access nobody granted on purpose — the column that
      makes the report actionable rather than merely exhaustive. */
  source: "role" | "organization" | "inherited" | "unknown";
};

export type AuditEvent = {
  id: number;
  event: string;
  /** Snapshot taken when the event was written, so a deleted account does not
      erase who acted. */
  actor_label: string;
  project: number | null;
  project_name: string | null;
  target_type: string;
  target_label: string;
  metadata: Record<string, unknown> & {
    module?: string;
    action?: string;
    code?: string;
    change?: string;
    role?: string;
    role_before?: string;
    moved_assignments?: number;
    cloned_from?: string;
    method?: string;
    path?: string;
  };
  ip: string | null;
  created_at: string;
};

export type AuditLogPage = {
  count: number;
  results: AuditEvent[];
  /** The event kinds actually present in this organization — the filter offers
      what exists rather than the full vocabulary. */
  events: string[];
};
