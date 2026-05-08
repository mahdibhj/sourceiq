"""The recommended grids — §4 of ROLES_AND_PERMISSIONS.md, as data.

This is **not** what the platform templates contain. Those were seeded to
reproduce the behaviour the backend had before the chantier, defects included,
so that no deployment ever revoked an access (§D-11). What lives here is the
target: what these roles *should* mean.

Moving an organization from one to the other is an act of administration, with
a diff shown first — see `hardening.py`. Keeping the target here rather than in
a migration is deliberate: a migration means what it meant the day it ran, and
this table is expected to keep evolving with the product.
"""

from .enums import ALL_ACTIONS, ORGANIZATION_MODULES, PROJECT_MODULES, Action, Module, ProjectAccess

V, E, R, A, M = Action.VIEW, Action.EDIT, Action.RUN, Action.APPROVE, Action.MANAGE

# owner and admin hold every verb on every module. Enumerating cells for them
# would be noise, and it is also what keeps `apply-recommended` from producing
# meaningless churn — stripping `approve` from a dashboard changes nothing an
# endpoint ever checks.
_EVERYTHING = {module: set(ALL_ACTIONS) for module in PROJECT_MODULES}

RECOMMENDED_PROJECT_GRIDS = {
    "owner": _EVERYTHING,
    "admin": _EVERYTHING,
    # Owns the analysis of the sources. Keeps `manage` on datasources — and therefore on
    # the connection secrets — which is what makes it the sensitive role of a
    # project. Loses `manage` on Agents Studio: an architect has no business
    # rewriting prompts.
    "architect": {
        Module.DASHBOARD: {V},
        Module.DATASOURCES: {M, R},
        Module.CATALOG: {E, R, A},
        Module.KPIS: {E, R, A},
        Module.SQLDEV: {E, R},
        Module.DOCUMENTATION: {E, R},
        Module.AGENTS_STUDIO: {V},
        Module.AGENTS_WORKSPACE: {V, R, A},
        Module.PROJECT_SETTINGS: {V},
    },
    # Writes and runs SQL. `run` but not `edit` on datasources: executes
    # against a connection without being able to change it.
    "sql_dev": {
        Module.DASHBOARD: {V},
        Module.DATASOURCES: {V, R},
        Module.CATALOG: {V, R},
        Module.KPIS: {V},
        Module.SQLDEV: {M, R},
        Module.DOCUMENTATION: {V},
        Module.AGENTS_WORKSPACE: {V, R},
    },
    # The most requested and most missing role: the external functional
    # consultant. Owns KPIs and Documentation, never sees a connection string.
    "analyst": {
        Module.DASHBOARD: {V},
        Module.CATALOG: {V, R, A},
        Module.KPIS: {M, R, A},
        Module.SQLDEV: {V, R},
        Module.DOCUMENTATION: {M, R, A},
        Module.AGENTS_WORKSPACE: {V, R},
    },
    # Builds and operates the agents. No datasources: the agents read the
    # catalog through their own tools, not through the user.
    "ai_engineer": {
        Module.DASHBOARD: {V},
        Module.DATASOURCES: {V},
        Module.CATALOG: {V},
        Module.KPIS: {V},
        Module.DOCUMENTATION: {V},
        Module.AGENTS_STUDIO: {M, R},
        Module.AGENTS_WORKSPACE: {M, R, A},
    },
    # Validates, never produces. Almost entirely view + approve — the "written
    # by AI, then validated by a human" of ARCHITECTURE.md turned into a
    # role instead of a spoken convention.
    "reviewer": {
        Module.DASHBOARD: {V},
        Module.DATASOURCES: {V},
        Module.CATALOG: {V, A},
        Module.KPIS: {V, A},
        Module.SQLDEV: {V},
        Module.DOCUMENTATION: {V, A},
        Module.AGENTS_STUDIO: {V},
        Module.AGENTS_WORKSPACE: {V, A},
        Module.PROJECT_SETTINGS: {V},
    },
    # Reads the deliverables. No datasources, no SQL Dev, no agents, no
    # settings — the real tightening compared with today, where a
    # viewer (and even a bare organization member) reads everything.
    "viewer": {
        Module.DASHBOARD: {V},
        Module.CATALOG: {V},
        Module.KPIS: {V},
        Module.DOCUMENTATION: {V},
    },
}

RECOMMENDED_ORGANIZATION_GRIDS = {
    # Everything, except on the audit log: it is append-only by design, so
    # `manage` there would name a power nothing implements.
    "owner": {
        **{module: set(ALL_ACTIONS) for module in ORGANIZATION_MODULES},
        Module.ORG_AUDIT: {V},
    },
    "admin": {
        Module.ORG_SETTINGS: {E},
        Module.ORG_MEMBERS: {M},
        Module.ORG_PROJECTS: {M},
        Module.ORG_BILLING: {V},
        Module.ORG_AUDIT: {V},
    },
    # No access to any data at all. The easiest separation of duties to
    # demonstrate in a client questionnaire, and it costs nothing to run.
    "billing": {Module.ORG_BILLING: {M}},
    # Reads everything, writes nothing, ever. The role for an external auditor
    # or a client CISO. Never `manage`, so never able to replace a secret.
    "auditor": {module: {V} for module in ORGANIZATION_MODULES},
    "member": {
        Module.ORG_SETTINGS: {V},
        Module.ORG_MEMBERS: {V},
        Module.ORG_PROJECTS: {E},
    },
}

RECOMMENDED_PROJECT_ACCESS = {
    # Owners and admins gain the full grid on every project of their
    # organization. A widening, and the honest one: without it the first
    # instinct is to self-assign a role everywhere, which grants the same
    # access with none of the trace.
    "owner": ProjectAccess.FULL,
    "admin": ProjectAccess.FULL,
    "billing": ProjectAccess.NONE,
    "auditor": ProjectAccess.VIEW,
    # The correction of C-2: reading a project requires a role on that project.
    "member": ProjectAccess.NONE,
}


# --- the templates that have no legacy counterpart, seeded by migration 0003 ---

NEW_PROJECT_ROLES = [
    ("analyst", "Analyst", "Owns the KPIs and the documentation. Never sees a connection string."),
    ("ai_engineer", "AI Engineer", "Builds and operates the agents."),
    ("reviewer", "Reviewer", "Validates what others — and the AI — produced. Approves without writing."),
]

NEW_ORGANIZATION_ROLES = [
    ("billing", "Billing", "Plan, usage and invoices. No access to any project data."),
    ("auditor", "Auditor", "Read-only across the organization, including the audit log. Never writes."),
]
