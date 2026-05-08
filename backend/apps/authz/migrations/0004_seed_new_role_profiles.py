"""Seed the five role templates that have no original role-based counterpart.

Unlike migration 0003, this one takes nothing away from anyone: `analyst`,
`ai_engineer`, `reviewer`, `billing` and `auditor` did not exist before, so
nobody holds them the day this runs. That is why they arrive by migration while
the *tightening* of the existing roles does not — see `hardening.py`.

The grids are copied literally from `recommended.py` at the time of writing
rather than imported: a migration must keep meaning what it meant the day it
ran, even after that module has moved on.
"""

from django.db import migrations

VIEW, EDIT, RUN, APPROVE, MANAGE = "view", "edit", "run", "approve", "manage"

IMPLIES = {MANAGE: (EDIT,), EDIT: (VIEW,), RUN: (VIEW,), APPROVE: (VIEW,)}

FIELD_BY_ACTION = {
    VIEW: "can_view",
    EDIT: "can_edit",
    RUN: "can_run",
    APPROVE: "can_approve",
    MANAGE: "can_manage",
}

ORGANIZATION_MODULES = ("org_settings", "org_members", "org_projects", "org_billing", "org_audit")

PROJECT_PROFILES = [
    {
        "code": "analyst",
        "name": "Analyst",
        "description": "Owns the KPIs and the documentation. Never sees a connection string.",
        "grid": {
            "dashboard": [VIEW],
            "catalog": [VIEW, RUN, APPROVE],
            "kpis": [MANAGE, RUN, APPROVE],
            "sqldev": [VIEW, RUN],
            "documentation": [MANAGE, RUN, APPROVE],
            "agents_workspace": [VIEW, RUN],
        },
    },
    {
        "code": "ai_engineer",
        "name": "AI Engineer",
        "description": "Builds and operates the agents.",
        "grid": {
            "dashboard": [VIEW],
            "datasources": [VIEW],
            "catalog": [VIEW],
            "kpis": [VIEW],
            "documentation": [VIEW],
            "agents_studio": [MANAGE, RUN],
            "agents_workspace": [MANAGE, RUN, APPROVE],
        },
    },
    {
        "code": "reviewer",
        "name": "Reviewer",
        "description": "Validates what others — and the AI — produced. Approves without writing.",
        "grid": {
            "dashboard": [VIEW],
            "datasources": [VIEW],
            "catalog": [VIEW, APPROVE],
            "kpis": [VIEW, APPROVE],
            "sqldev": [VIEW],
            "documentation": [VIEW, APPROVE],
            "agents_studio": [VIEW],
            "agents_workspace": [VIEW, APPROVE],
            "project_settings": [VIEW],
        },
    },
]

ORGANIZATION_PROFILES = [
    {
        "code": "billing",
        "name": "Billing",
        "description": "Plan, usage and invoices. No access to any project data.",
        "project_access": "none",
        "grid": {"org_billing": [MANAGE]},
    },
    {
        "code": "auditor",
        "name": "Auditor",
        "description": "Read-only across the organization, including the audit log. Never writes.",
        "project_access": "view",
        "grid": {module: [VIEW] for module in ORGANIZATION_MODULES},
    },
]


def expand(actions):
    resolved = set(actions)
    pending = list(resolved)
    while pending:
        for implied in IMPLIES.get(pending.pop(), ()):
            if implied not in resolved:
                resolved.add(implied)
                pending.append(implied)
    return resolved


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
                    "is_system": False,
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
    RoleProfile = apps.get_model("authz", "RoleProfile")
    codes = [definition["code"] for definition in PROJECT_PROFILES + ORGANIZATION_PROFILES]
    # PROTECT will raise if any of them is still assigned, which is correct:
    # a reverse migration must not silently orphan an assignment.
    RoleProfile.objects.filter(is_builtin=True, code__in=codes).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("authz", "0003_seed_builtin_role_profiles"),
    ]

    operations = [
        migrations.RunPython(seed, unseed),
    ]
