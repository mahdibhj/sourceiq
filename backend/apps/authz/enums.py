"""The vocabulary of the authorization model: what can be governed (`Module`),
and how far (`Action`).

Kept in its own module, free of any model import, so that migrations, the
resolver, permission classes and serializers can all depend on it without
importing each other. See ROLES_AND_PERMISSIONS.md.
"""

from django.db import models


class Scope(models.TextChoices):
    """What a RoleProfile can be *assigned to*.

    Distinct from where a profile is *defined* (its `organization`/`project`
    FKs) — a project-scoped profile can be defined globally (a builtin), by an
    organization, or inside a single project.
    """

    ORGANIZATION = "organization", "Organization"
    PROJECT = "project", "Project"


class Module(models.TextChoices):
    """The unit of authorization.

    Deliberately the sidebar entry, not the Django app and not the endpoint:
    it is the only cut a client administrator can configure without having it
    explained to them. Several apps therefore collapse into one module —
    `knowledge` and the datasource-scoped `origin_systems` views both live
    under DATASOURCES, because that is where the user meets them.
    """

    # --- project modules, in sidebar order (frontend project-sidebar.tsx) ---
    DASHBOARD = "dashboard", "Dashboard"
    DATASOURCES = "datasources", "Datasources"
    CATALOG = "catalog", "Catalog"
    KPIS = "kpis", "KPIs"
    SQLDEV = "sqldev", "SQL Dev"
    DOCUMENTATION = "documentation", "Documentation"
    AGENTS_STUDIO = "agents_studio", "Agents Studio"
    AGENTS_WORKSPACE = "agents_workspace", "Agents Workspace"
    PROJECT_SETTINGS = "project_settings", "Project settings"

    # --- organization modules ---
    ORG_SETTINGS = "org_settings", "Organization settings"
    ORG_MEMBERS = "org_members", "Members and invitations"
    ORG_PROJECTS = "org_projects", "Projects"
    ORG_BILLING = "org_billing", "Billing and usage"
    ORG_AUDIT = "org_audit", "Audit log"


PROJECT_MODULES = (
    Module.DASHBOARD,
    Module.DATASOURCES,
    Module.CATALOG,
    Module.KPIS,
    Module.SQLDEV,
    Module.DOCUMENTATION,
    Module.AGENTS_STUDIO,
    Module.AGENTS_WORKSPACE,
    Module.PROJECT_SETTINGS,
)

ORGANIZATION_MODULES = (
    Module.ORG_SETTINGS,
    Module.ORG_MEMBERS,
    Module.ORG_PROJECTS,
    Module.ORG_BILLING,
    Module.ORG_AUDIT,
)

MODULES_BY_SCOPE = {
    Scope.PROJECT: frozenset(PROJECT_MODULES),
    Scope.ORGANIZATION: frozenset(ORGANIZATION_MODULES),
}


class Action(models.TextChoices):
    """The five verbs. `run` and `approve` are deliberately *orthogonal* to
    `edit` — that orthogonality is the whole point of the model: a business
    reviewer approves without writing, a sql_dev executes against a connection
    without being able to change it.

    `manage` is the only verb that reaches secrets (replace, never read — the
    serializers stay write_only). It is the verb to watch in an access review.
    """

    VIEW = "view", "View"
    EDIT = "edit", "Edit"
    RUN = "run", "Run"
    APPROVE = "approve", "Approve"
    MANAGE = "manage", "Manage"


ALL_ACTIONS = frozenset(Action.values)

# manage ⟹ edit ⟹ view ; run ⟹ view ; approve ⟹ view  (§D-3)
IMPLIES = {
    Action.MANAGE: (Action.EDIT,),
    Action.EDIT: (Action.VIEW,),
    Action.RUN: (Action.VIEW,),
    Action.APPROVE: (Action.VIEW,),
}


def closure(actions):
    """Expand a set of actions with everything they imply, transitively.

    Applied on save (ModulePermission.clean) so a grid ticked in any order
    normalizes itself, and applied again in the resolver so a row written
    directly in SQL or by a migration cannot produce an inconsistent grid.
    """
    resolved = set(actions)
    pending = list(resolved)
    while pending:
        for implied in IMPLIES.get(pending.pop(), ()):
            if implied not in resolved:
                resolved.add(implied)
                pending.append(implied)
    return frozenset(resolved)


class ProjectAccess(models.TextChoices):
    """What an *organization*-scoped profile implicitly grants on every project
    of that organization, before any UserProjectRole is considered (§D-5).

    Additive, like everything else in this model — an explicit project role can
    only ever add to it. There is no negative grant anywhere: a system mixing
    allow and deny is no longer explainable to an auditor.
    """

    NONE = "none", "No implicit project access"
    VIEW = "view", "Read-only on every project"
    FULL = "full", "Full access on every project"
