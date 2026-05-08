"""Seed the platform builtin role profiles.

**These grids reproduce the authorization behaviour of the repository as it
stands before ROLES_AND_PERMISSIONS.md, defects included.** That is decision
D-11 of that document, and it is the reason this migration can be deployed
without anyone losing an access on the day it runs. The recommended, tighter
grids of §4.2 arrive later as a deliberate act of administration, never as a
side effect of a deployment.

What "before" means, precisely, established by reading the permission classes:

* Reads — `HasProjectRole.has_permission` (apps/projects/permissions.py:44-48)
  returns True for every SAFE method as soon as the caller is a member of the
  *organization*; the UserProjectRole is never consulted. Hence: every
  organization role carries `project_access = view`, and every project role
  carries `view` on every project module.
* Writes — `MANAGE_ROLES = (owner, admin, architect)` on every project module but settings
  (apps/datasources/views.py:22), plus `sql_dev` on SQL Dev only
  (apps/sqldev/views.py:16-21).
* Project settings — members need owner/admin (apps/projects/views.py:88) and
  LLM keys need `KEY_MANAGE_ROLES = (owner, admin)` (apps/llm/views.py:15), so
  architect and sql_dev get `view` there and nothing more.

Two deliberate departures, both of which take nothing away from anyone:

* `org_audit` did not exist before this chantier, so there is no prior
  behaviour to preserve; organization owners and admins are given `view` on it.
  No endpoint reads that module yet.
* `member_scoped` is seeded but assigned to nobody. It is the destination of
  the per-organization opt-out from the inherited read described in D-11 —
  the one tightening that has to be decided organization by organization,
  because it is the one that revokes access from real people.

Every literal below is inlined rather than imported from apps/authz/enums.py:
a migration must keep meaning what it meant the day it ran, even after the
enumeration it was written against has moved on.
"""

from django.db import migrations

VIEW, EDIT, RUN, APPROVE, MANAGE = "view", "edit", "run", "approve", "manage"
ALL = (VIEW, EDIT, RUN, APPROVE, MANAGE)

IMPLIES = {MANAGE: (EDIT,), EDIT: (VIEW,), RUN: (VIEW,), APPROVE: (VIEW,)}

PROJECT_MODULES = (
    "dashboard",
    "datasources",
    "catalog",
    "kpis",
    "sqldev",
    "documentation",
    "agents_studio",
    "agents_workspace",
    "project_settings",
)

# Everything a MANAGE_ROLES holder could write before this chantier — i.e. all
# project modules except project settings, which needed owner/admin.
LEGACY_MANAGE_MODULES = tuple(m for m in PROJECT_MODULES if m != "project_settings")

ORGANIZATION_MODULES = ("org_settings", "org_members", "org_projects", "org_billing", "org_audit")


def expand(actions):
    resolved = set(actions)
    pending = list(resolved)
    while pending:
        for implied in IMPLIES.get(pending.pop(), ()):
            if implied not in resolved:
                resolved.add(implied)
                pending.append(implied)
    return resolved


def view_everywhere(modules):
    return {module: [VIEW] for module in modules}


def merge(base, overrides):
    grid = {module: list(actions) for module, actions in base.items()}
    grid.update({module: list(actions) for module, actions in overrides.items()})
    return grid


PROJECT_PROFILES = [
    {
        "code": "owner",
        "name": "Owner",
        "description": "Full control of the project, including deleting it and transferring ownership.",
        "is_system": True,
        "grid": {module: ALL for module in PROJECT_MODULES},
    },
    {
        "code": "admin",
        "name": "Admin",
        "description": "Everything except deleting the project and transferring ownership.",
        "grid": {module: ALL for module in PROJECT_MODULES},
    },
    {
        "code": "architect",
        "name": "Architect",
        "description": "Owns the analysis of the sources: datasources, catalog, KPIs, documentation.",
        "grid": merge(
            view_everywhere(PROJECT_MODULES),
            {module: ALL for module in LEGACY_MANAGE_MODULES},
        ),
    },
    {
        "code": "sql_dev",
        "name": "SQL Dev",
        "description": "Writes and runs SQL.",
        "grid": merge(view_everywhere(PROJECT_MODULES), {"sqldev": ALL}),
    },
    {
        "code": "viewer",
        "name": "Viewer",
        "description": "Reads the project's deliverables.",
        "grid": view_everywhere(PROJECT_MODULES),
    },
]

ORGANIZATION_PROFILES = [
    {
        "code": "owner",
        "name": "Owner",
        "description": "Owns the organization: members, settings, plan and billing.",
        "is_system": True,
        "project_access": "view",
        "grid": {
            "org_settings": ALL,
            "org_members": ALL,
            "org_projects": ALL,
            "org_billing": ALL,
            "org_audit": [VIEW],
        },
    },
    {
        "code": "admin",
        "name": "Admin",
        "description": "Manages members, settings and projects of the organization.",
        "project_access": "view",
        "grid": {
            "org_settings": ALL,
            "org_members": ALL,
            "org_projects": ALL,
            "org_billing": ALL,
            "org_audit": [VIEW],
        },
    },
    {
        "code": "member",
        "name": "Member (inherited read)",
        "description": (
            "Historic default: can create projects, and reads every project of the organization "
            "whether or not a role was ever granted on it."
        ),
        "project_access": "view",
        "grid": {
            "org_settings": [VIEW],
            "org_members": [VIEW],
            "org_projects": [EDIT],
            "org_billing": [VIEW],
        },
    },
    {
        "code": "member_scoped",
        "name": "Member",
        "description": (
            "Same as Member, without the inherited read: access to a project requires an explicit "
            "role on that project."
        ),
        "project_access": "none",
        "grid": {
            "org_settings": [VIEW],
            "org_members": [VIEW],
            "org_projects": [EDIT],
            "org_billing": [VIEW],
        },
    },
]

FIELD_BY_ACTION = {
    VIEW: "can_view",
    EDIT: "can_edit",
    RUN: "can_run",
    APPROVE: "can_approve",
    MANAGE: "can_manage",
}


def seed(apps, schema_editor):
    RoleProfile = apps.get_model("authz", "RoleProfile")
    ModulePermission = apps.get_model("authz", "ModulePermission")

    for scope, definitions in (("project", PROJECT_PROFILES), ("organization", ORGANIZATION_PROFILES)):
        for definition in definitions:
            profile, _ = RoleProfile.objects.get_or_create(
                code=definition["code"],
                scope=scope,
                organization=None,
                project=None,
                defaults={
                    "name": definition["name"],
                    "description": definition["description"],
                    "is_builtin": True,
                    "is_system": definition.get("is_system", False),
                    "project_access": definition.get("project_access", "none"),
                },
            )
            for module, actions in definition["grid"].items():
                resolved = expand(actions)
                ModulePermission.objects.update_or_create(
                    profile=profile,
                    module=module,
                    defaults={field: action in resolved for action, field in FIELD_BY_ACTION.items()},
                )


def unseed(apps, schema_editor):
    # Deliberately not filtered on "unassigned": the PROTECT on
    # UserProjectRole.role_profile must raise loudly if anything still points
    # at a builtin, rather than let a reverse migration silently orphan it.
    RoleProfile = apps.get_model("authz", "RoleProfile")
    RoleProfile.objects.filter(is_builtin=True).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("authz", "0002_initial"),
    ]

    operations = [
        migrations.RunPython(seed, unseed),
    ]
