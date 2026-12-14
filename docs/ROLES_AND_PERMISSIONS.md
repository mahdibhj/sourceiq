# Roles and permissions

SourceIQ authorizes every request against a **role × module × verb** grid that is configurable per
organization and per project. This document describes that model: the vocabulary (modules and
verbs), how role profiles are stored and resolved, where the checks are enforced, the built-in and
recommended roles, the administration and audit endpoints, and the frontend that consumes the result.

Code lives in `backend/apps/authz` (model, resolver, permission classes, administration API) and
`backend/apps/audit` (the append-only audit trail). Security context is in
[`SECURITY_REVIEW.md`](./SECURITY_REVIEW.md).

---

## 1. Overview — four layers

```
L0  Platform       — who operates the product            is_superuser / is_staff
L1  Organization   — who gets in, who pays, who audits   OrganizationMembership → RoleProfile (organization scope)
L2  Project        — who does what, module by module     UserProjectRole        → RoleProfile (project scope)
L3  Data           — how far the data itself goes        per-datasource LLM exposure, encryption, read-only SQL
```

The rule that governs the whole model:

> The **organization** decides who gets in. The **project** decides who does what. The **module**
> decides how far. Nothing is granted by default at any of these three levels.

Layer L3 is independent of this document: per-datasource LLM data exposure
([`DATA_FLOW.md`](./DATA_FLOW.md)), Fernet encryption of secrets at rest, `write_only` serializers
on every secret, the read-only SQL guard, and the deny-by-default tool registry of the agents.

Organization isolation is orthogonal to the grid and stays where it was:
`OrganizationScopedQuerySetMixin` filters querysets by organization, and anything whose existence
must not leak answers **404, not 403**.

### Out of scope

| Not covered | Why |
|---|---|
| MFA, account lockout | Authentication, not authorization |
| SSO / SAML / SCIM | Would map identity-provider groups onto `RoleProfile`s; this model is the prerequisite |
| Row/column-level security on the **client's** data | Those are the client's databases; their RLS lives there |
| ABAC / dynamic conditions ("business hours only") | Complexity without demand |
| Roles on individual objects (this KPI, that datasource) | See §10 |

---

## 2. Vocabulary — modules and verbs

Defined in `backend/apps/authz/enums.py` (`Module`, `Action`, `PROJECT_MODULES`,
`ORGANIZATION_MODULES`), deliberately free of model imports so migrations, the resolver, permission
classes and serializers can all depend on it.

### 2.1 The module is the unit of authorization

Not the Django app (too fine: `knowledge` and `catalog` are one thing to the user), not the endpoint
(unmanageable), not the screen (unstable). A module is what the user sees in the sidebar — the only
cut a client administrator can configure without having it explained.

**9 project modules**, in sidebar order:

| Code | Module | Backend coverage | Sidebar entries |
|------|--------|------------------|-----------------|
| `dashboard` | Dashboard | `projects` (`ProjectDashboardView`, `ProjectDashboardBreakdownView`) | Overview |
| `datasources` | Datasources | `datasources`, `knowledge`, datasource-scoped `origin_systems` views | Data Sources |
| `catalog` | Catalog | `catalog` (introspection, profiling, quality rules, relationships), project lineage | Discovery, Schema Explorer, Data Profiling, Quality & Integrity, Relationships, Data Lineage, Knowledge Graph |
| `kpis` | KPIs | `kpis` | Business Rules & KPIs |
| `sqldev` | SQL Dev | `sqldev` | SQL Intelligence |
| `documentation` | Documentation | `documentation` | Documentation |
| `agents_studio` | Agents Studio | `agents_studio` | Agents Studio |
| `agents_workspace` | Agents Workspace | `agents_workspace`, `agents_realtime`, `agents_runtime` | Agents Workspace |
| `project_settings` | Project settings | `projects` (members), `llm` (LLM provider keys, call logs), project role profiles | Settings |

**5 organization modules**:

| Code | Module | Covers |
|------|--------|--------|
| `org_settings` | Organization settings | Name, slug, preferences (`OrganizationViewSet` retrieve/update) |
| `org_members` | Members and invitations | `OrganizationMembership`, organization role profiles, recommended-roles plan, inherited-access report |
| `org_projects` | Projects | Listing projects of the organization and **creating** one (`OrganizationProjectsViewSet`) |
| `org_billing` | Billing and usage | Reserved; no endpoint reads it yet |
| `org_audit` | Audit log | `GET organizations/{slug}/audit/`, the access review |

### 2.2 Five verbs, with explicit implications

| Verb | Meaning | Examples |
|------|---------|----------|
| `view` | Read | Open the module, list, see a detail |
| `edit` | Create / modify / delete content | Create a KPI, rename a catalog entry, edit a worksheet |
| `run` | Trigger a **costly or side-effecting execution** | LLM generation, SQL against the client database, an agent run, fetching a URL |
| `approve` | **Validate** what an AI or a peer produced | Bulk-approve catalog descriptions, build (publish) a document, resume a paused autonomous agent |
| `manage` | Configure the module, **replace a secret**, change a connection | Edit a datasource connection, set an LLM API key, manage agent secrets |

Implications (`IMPLIES` / `closure()` in `enums.py`):

```
manage ⟹ edit ⟹ view
run    ⟹ view
approve⟹ view
```

They are applied when a `ModulePermission` is saved (`clean()` *sets* the implied booleans rather than
raising an error, so a grid ticked in any order normalizes itself) and applied again by the resolver, so a
row written by raw SQL or a data migration cannot produce `manage` without `view`.

`run` and `approve` are **orthogonal** to `edit` — that is the point of the model: a reviewer approves
without writing, an analyst runs a query without being able to change the catalog, a `sql_dev`
executes SQL without touching connection secrets.

`manage` is the only verb that reaches **secrets**, in the sense of *replacing* them — never reading
them: serializers are `write_only`, nobody reads a secret back. It is the verb to watch in an access
review.

---

## 3. Data model

### 3.1 `RoleProfile` and `ModulePermission` (`apps/authz/models.py`)

A role is a table row, not a `TextChoices`: requests of the form "we need a role that does *almost*
that" become a screen operation instead of a deployment.

```
RoleProfile
  code            SlugField                     # owner, admin, analyst, my_custom_role…
  name            CharField
  description     TextField(blank)
  scope           organization | project        # what it can be *assigned to*
  organization    FK Organization  null  CASCADE  related_name="role_profiles"   # where it is *defined*
  project         FK Project       null  CASCADE  related_name="role_profiles"   #   (both NULL = builtin)
  project_access  none | view | full  default=none   # organization scope only, see §4
  is_builtin      Bool   # platform template, read-only through the API
  is_system       Bool   # owner: never editable, never deletable
  cloned_from     FK self  null  SET_NULL
  created_at / updated_at

ModulePermission                     # one row per (profile, module); no row = no access
  profile     FK RoleProfile  CASCADE  related_name="permissions"
  module      CharField choices=Module
  can_view / can_edit / can_run / can_approve / can_manage   Bool
  UniqueConstraint(profile, module)
```

Two independent axes, named apart:

| `organization` | `project` | Nature | Editable by |
|---|---|---|---|
| `NULL` | `NULL` | **Platform template** (builtin) | Nobody through the API (migrations + Django admin) |
| set | `NULL` | **Organization custom role**, reusable on all its projects | `org_members: manage` |
| set or `NULL` | set | **Project custom role**, exists only there | `project_settings: manage` |

Constraints on `RoleProfile`:

- three **partial** unique constraints — `(scope, code)` among builtins, `(organization, scope, code)`
  among organization roles, `(project, code)` among project roles. A single unique tuple on
  `(organization, project, code)` would not work: in PostgreSQL a `NULL` is distinct from every
  other `NULL`, so two builtins coded `analyst` would both be accepted. `scope` is part of the key
  because `owner` legitimately names both an organization role and a project role;
- `project_owned_profile_is_project_scoped` — a profile defined inside a project is project-scoped;
- `builtin_role_profile_is_global` — builtin ⟺ both foreign keys `NULL`;
- `project_access_only_on_org_scope` — `project_access` is an organization-role notion.

A custom role is always created by **cloning** an existing one — a grid is never built from nothing.

### 3.2 Assignments

`UserProjectRole.role` and `OrganizationMembership.role` remain `CharField`s, each with a nullable
foreign key:

```
UserProjectRole.role_profile         FK RoleProfile  null  PROTECT  related_name="project_assignments"
OrganizationMembership.role_profile  FK RoleProfile  null  PROTECT  related_name="org_assignments"
```

- `role_profile` **NULL** → the assignment resolves through the builtin whose `(scope, code)` matches
  the `role` string.
- `role_profile` **set** → that profile is authoritative; `role` is only a display label.

`UserProjectRole` is unique on `(user, project, role)`, not `(user, project)`: a person can hold
several roles on one project, and their grids are combined by union (§4).

Role values: project — `owner`, `admin`, `architect`, `sql_dev`, `analyst`, `ai_engineer`,
`reviewer`, `viewer`; organization — `owner`, `admin`, `billing`, `auditor`, `member`.

`PROTECT` makes deleting a still-assigned profile fail loudly; the API turns that into a 409 with the
assignment count. One consequence: deleting an **organization** whose memberships point at its own
custom profiles is blocked by the same `PROTECT` — an organization-deletion path must detach
`role_profile` first. Nothing in the product deletes organizations today.

---

## 4. Resolution — a union, nothing else

`apps/authz/resolver.py`, a pure function of (user, project):

1. `user.is_superuser` → full grid. Break-glass; recorded once per request as a `superuser.access`
   audit event by the permission layer (the resolver itself has no side effects).
2. No `OrganizationMembership` in the project's organization → **`None`**, which callers translate
   into `Http404`.
3. The organization role contributes an **implicit grid** on every project module, set by its
   `project_access`: `none` (nothing), `view` (read-only everywhere), `full` (everything).
4. Each `UserProjectRole` contributes its profile's explicit grid.
5. The result is the **union (boolean OR)** of 3 and 4. An empty union means 404 on the whole project.

Union, not intersection or "strongest role wins": holding several roles is a real, additive case
(someone is *both* an analyst and an agents engineer).

**`project_access` never caps anything.** An organization `auditor` who is also given `architect` on
one project is an architect on that project. A cap would be a *deny*, and the model has **no deny
anywhere**: a system mixing allow and deny stops being explainable to an auditor. The additional
grant is a deliberate act of a project administrator and appears as such in the access review.

API of the resolver:

```python
def effective_project_grid(user, project) -> Grid | None      # None = not an org member → 404
def effective_organization_grid(user, organization) -> Grid | None
def can(grid, module, action) -> bool                         # never queries the database
def merge(*grids) -> Grid                                     # the union
def project_grid_for_request(request, project) -> Grid | None # memoized on the request
def organization_grid_for_request(request, organization) -> Grid | None
```

`Grid` is `dict[Module, frozenset[Action]]`; a module absent from the grid means no access. `None`
is distinct from an empty grid: the first means "this organization does not exist for you", the
second "you are a member, but this project is not open to you".

**Query cost is bounded and independent of the number of roles held**: membership, project roles,
profiles plus their prefetch — never one query per role or per endpoint. An `assertNumQueries` test
locks it.

The grid is memoized **on the request object**, not in a shared cache: grids change rarely but must
take effect **immediately**. A cross-request cache would open a window during which a revoked access
still works.

---

## 5. Enforcement

### 5.1 Permission classes (`apps/authz/permissions.py`)

```python
permission_classes = (HasModulePermission(Module.CATALOG),)                # project-scoped, view exposes get_project()
permission_classes = (HasOrganizationModulePermission(Module.ORG_MEMBERS),) # org-scoped, view exposes get_organization()
```

A view without a resolvable module raises `ImproperlyConfigured` — a forgotten declaration is a
configuration error, never an open door.

**Which verb a request needs**, most specific first (`_required_action`):

1. the `action` argument passed to the permission class;
2. `view.required_action_map` — keyed by ViewSet action (`{"run": Action.RUN}`);
3. `view.required_action_by_method` — keyed by HTTP method, for an `APIView` whose methods mean
   different things (e.g. `POST` executes, `DELETE` edits);
4. `view.required_write_action` — raises the bar for non-safe methods only, leaving reads at `view`;
5. `view.required_action` — a scalar, which also applies to `GET`;
6. default: `GET/HEAD/OPTIONS → view`, `POST/PUT/PATCH/DELETE → edit`.

`required_write_action` is the form to use for anything touching secrets: a scalar
`required_action = MANAGE` would also stop everyone who can merely *read* the list (an architect
listing configured LLM providers, for instance).

`required_action` may also be a property computed from the request. `DataSourceViewSet` does this:
see §5.3.

### 5.2 Response codes

| Situation | Response |
|---|---|
| Not a member of the owning organization | `404` |
| Member, but no `view` on the module | `404` — the module does not exist for this caller; project structure is not disclosed |
| `view` on the module, but not the verb attempted | `403`, and an `authz.denied` audit event (module, verb, path, user, IP) |

With `view`, the caller can see the object, so an explicit 403 is more honest than pretending it does
not exist.

### 5.3 Where `run`, `approve` and `manage` are required

One rule, applied everywhere:

> `run` guards endpoints whose effect is an **execution that editing does not provide**: an outbound
> call to a caller-chosen host, a read of the client's database, an on-demand LLM generation, an
> agent run. `approve` guards endpoints whose **only purpose is to validate**. `manage` guards
> anything that touches a **secret or a connection**.

Only **non-safe methods** carry these overrides; `GET`s stay at `view`. A consequence:
`SchemaPreviewView`, a `GET` that opens a live connection to the client database, requires `view`.

| Verb | Endpoints |
|---|---|
| `run` | Ad hoc connection test · API endpoint discovery and `try_endpoint` · catalog introspection and profile-all · the three Schema Narrator generations (datasource, tables, columns) · running quality rules and quality checks · document ingestion (upload, URL, text) and re-analysis · origin-system assignment (`POST`) · KPI text and KPI extraction, KPI lineage suggestions · document export (PDF/DOCX) · SQL Intelligence `chat`, `suggest_tables`, `preview`, routine scan · Agents Studio: graph validation, test run, run cancel, test cases, charters and charter evaluations, planner, node-configuration and answer-structure suggestions, autonomous run cancel · Agents Workspace: send message, get answer |
| `approve` | Bulk approval of AI catalog descriptions (`DataSourceApproveAllDescriptionsView`) · **document build** (`DocumentBuildView` — freezes a snapshot and bumps the version, so a `reviewer` can publish without rewriting a block) · **resume a paused autonomous agent** (`AutonomousRunResumeView`) |
| `manage` | LLM provider keys (`LLMProviderConfigViewSet`, `LLMProviderConfigDetailViewSet`, write only) · agent secrets (`WorkflowSecretsViewSet`, write only) · **creating a datasource** (`ProjectDataSourcesViewSet`, write only) · **changing a datasource's connection** (`DataSourceViewSet`) |

**Datasources: the whole connection, not just the secret.** Replacing a database password or an API
secret requires `manage`, and so does changing **where it points** — host, port, database, user,
URL, authentication, headers. Changing the host of a database or the URL of an API while leaving the
secret in place would send that secret to the new address on the next connection test. The verb is
decided on the request body (`touches_connection` in `apps/datasources/views.py`, read by a
`required_action` property): a value sent back **unchanged** does not count, so an `edit` role can
still rename a datasource or set its LLM data exposure from the same drawer. Creating a datasource
defines a connection, hence `manage`. In the UI, "New datasource" only appears with
`datasources: manage`, and the connection section of the drawer is replaced by a sentence explaining
why. Tests: `ConnectionNeedsManageTests` (`apps/datasources/test_api_datasources.py`).

### 5.4 Views deliberately outside the plain module check

- **`ProjectViewSet`** (`/projects/{id}/`) uses `ProjectAccessPermission`
  (`apps/projects/permissions.py`). The project shell fetches this row on every navigation, so
  **reading** it requires only *some* access to the project (any non-empty grid); **writing** it
  requires `project_settings: edit`. Gating the read on `project_settings: view` would lock
  `sql_dev`, `analyst`, `ai_engineer` and `viewer` out of every project. It still declares
  `module = PROJECT_SETTINGS` for the completeness test.
- **`ProjectUiOrderView`** uses `IsProjectMember`: any project member may read and write their own
  per-user drag-order preferences. The row is always scoped to `request.user`, so expressing it as
  `dashboard: edit` would narrow it to managers for no gain. It declares a module for the
  completeness test.
- **`WorkflowGraphView`** uses `HasModulePermissionOrLegacyRead(Module.AGENTS_STUDIO)`
  (`apps/agents_studio/permissions.py`): a **read** of a workflow whose status is `LEGACY` bypasses
  the owning organization's membership check, because a Legacy agent is a platform-wide default that
  sessions in any organization can chat with. Writes stay organization-scoped. This exception is
  tracked in [`SECURITY_REVIEW.md`](./SECURITY_REVIEW.md) (S-38, accepted).
- **`OrganizationViewSet`**: `retrieve`/`update` check `org_settings`; `list` (every organization the
  caller belongs to) and `create` (before any organization exists) only require authentication. The
  creator becomes the organization `owner`.

### 5.5 The completeness guard — `EveryViewDeclaresItsModuleTests`

`apps/authz/tests.py::EveryViewDeclaresItsModuleTests` walks the URLconf, resolves every routed view
and **fails if one is reachable without an authorization decision** — a `module` attribute, or a
permission class carrying `_authz_module` (the module is a closure argument, so the generated classes
expose it for introspection). A new view cannot ship without declaring its module: deny-by-default
at the routing level, the same posture as the agents' tool registry.

Exemptions are a dictionary of *decisions*, each with its reason: framework views (DRF router index,
admin redirect, OpenAPI schema and Swagger UI), authentication views (login, logout, register, token
refresh, own profile — the caller has no grid yet), platform reference data (`DBTypeViewSet`,
`KpiDomainViewSet`), and the platform origin-systems catalogue (staff-administered, not
project-scoped). Two further assertions keep the list honest: an exemption without a reason fails,
and an exemption whose view no longer exists fails.

---

## 6. Built-in templates

Seeded by `apps/authz/migrations/0003_seed_builtin_role_profiles.py` and
`0004_seed_new_role_profiles.py`. Migrations inline their literals rather than importing `enums.py`
or `recommended.py`, so they keep meaning what they meant when they ran.

Templates for roles that predate the module model (`owner`, `admin`, `architect`, `sql_dev`,
`viewer`; organization `owner`, `admin`, `member`) **reproduce the permissive defaults** so that
seeding them revoked nobody's access. The tighter target grids (§7) are applied per organization as
an explicit administrative act (§8).

**Project templates**

| Template | Grid |
|---|---|
| `owner` (system) | Every verb on every module |
| `admin` | Every verb on every module |
| `architect` | Every verb on the 8 content modules, `view` on `project_settings` |
| `sql_dev` | Every verb on `sqldev`, `view` everywhere else |
| `viewer` | `view` on every module |
| `analyst`, `ai_engineer`, `reviewer` | The recommended grids of §7.2 |

**Organization templates**

| Template | `project_access` | Grid |
|---|---|---|
| `owner` (system) | `view` | Everything on settings, members, projects, billing; `view` on audit |
| `admin` | `view` | Same as owner |
| `member` ("Member (inherited read)") | `view` | `org_settings: view`, `org_members: view`, `org_projects: edit`, `org_billing: view` |
| `member_scoped` ("Member") | `none` | Same grid as `member`, **without** the inherited read: a project requires an explicit role on it |
| `billing`, `auditor` | see §7.1 | The recommended grids of §7.1 |

`member_scoped` is the destination of the inherited-access revocation (§8.2) and is assigned to nobody
until an administrator uses it.

---

## 7. Recommended roles

`apps/authz/recommended.py` holds the **target** grids — what each role should mean. It is data, not a
migration, so it can evolve with the product. Notation: `V` view · `E` edit · `R` run · `A` approve ·
`M` manage · `–` no access. Implications are implicit (`M` implies `E` and `V`).

### 7.1 Organization roles

| Organization module | `owner` | `admin` | `billing` | `auditor` | `member` |
|---|:-:|:-:|:-:|:-:|:-:|
| `org_settings` | all | E | – | V | V |
| `org_members` | all | M | – | V | V |
| `org_projects` | all | M | – | V | **E** |
| `org_billing` | all | V | M | V | – |
| `org_audit` | V | V | – | V | – |
| **Implicit project access** | **full** | **full** | **none** | **view** | **none — only its `UserProjectRole`s** |

- **`owner` holds everything except `manage` on `org_audit`**: the audit log is append-only by
  design, so `manage` there would name a power nothing implements.
- **`billing` has no access to any data.** The easiest separation of duties to demonstrate.
- **`auditor` reads everything and writes nothing.** Never `manage`, so never able to replace a secret.
- **`member` keeps `org_projects: edit`** — the right to create a project, modelled and therefore
  revocable.
- **`owner` and `admin` get `full` project access**: without it, the first instinct of an admin is to
  self-assign a role everywhere, which grants the same access without the trace.

### 7.2 Project roles

| Module | `owner` | `admin` | `architect` | `sql_dev` | `analyst` | `ai_engineer` | `reviewer` | `viewer` |
|---|:-:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|
| `dashboard` | all | all | V | V | V | V | V | V |
| `datasources` | all | all | MR | VR | – | V | V | – |
| `catalog` | all | all | ERA | VR | VRA | V | VA | V |
| `kpis` | all | all | ERA | V | MRA | V | VA | V |
| `sqldev` | all | all | ER | MR | VR | – | V | – |
| `documentation` | all | all | ER | V | MRA | V | VA | V |
| `agents_studio` | all | all | V | – | – | MR | V | – |
| `agents_workspace` | all | all | VRA | VR | VR | MRA | VA | – |
| `project_settings` | all | all | V | – | – | – | V | – |

`owner` and `admin` hold every verb on every module (`_EVERYTHING`); enumerating cells for them would
be noise, and stripping a verb that no endpoint checks would only produce meaningless churn when the
recommendation is applied.

| Role | In one sentence | What matters |
|---|---|---|
| `owner` | Responsible for the project | System role; a project must keep at least one owner ("Cannot remove the last owner of a project") |
| `admin` | Everything except deleting the project and transferring ownership | The delegation role |
| `architect` | Leads the analysis of the sources: datasources, catalog, KPIs, SQL | Keeps `manage` on datasources — and therefore on connection secrets: the sensitive role of a project. No `manage` on Agents Studio |
| `sql_dev` | Writes and runs SQL | `MR` on SQL Dev, `VR` on datasources: **runs** against a connection without being able to **change** it |
| `analyst` | Owns KPIs and documentation | `–` on datasources: never sees a connection string. The external functional consultant profile |
| `ai_engineer` | Builds and operates the agents | `MR` on Agents Studio, `view` only on datasources and catalog. Agents read the catalog through their own tools |
| `reviewer` | Validates, does not produce | Almost entirely `V` + `A`: "written by AI, then validated by a human" as a role rather than a convention |
| `viewer` | Reads the deliverables | Dashboard, catalog, KPIs, documentation only — no datasources, SQL Dev, agents or settings |

### 7.3 Two compositions

- **External consultant on a KPI engagement**: `analyst` alone. Opens Dashboard, Catalog (read and
  approve), KPIs, Documentation, SQL Dev (read and run), Agents Workspace. Never sees Datasources,
  Agents Studio or settings — no connection string, no LLM key.
- **Data engineer who also builds agents**: `sql_dev` + `ai_engineer`, two `UserProjectRole` rows,
  grids combined by union. No custom role needed.

---

## 8. Administration

### 8.1 Applying the recommended roles — clone and reassign

`GET organizations/{slug}/role-profiles/recommended/` returns the plan; `POST` with
`{"confirm": true}` applies it (`apps/authz/hardening.py`). Builtin templates are **never modified**:
applying the recommendation creates, inside the organization, **its own copy** of each affected role
carrying the target grid (`project_access` included), and repoints that organization's assignments
to it. An organization that does nothing keeps working exactly as before, and the builtins remain a
readable reference.

Properties, all tested:

- **`GET` computes, `POST` applies**, through the same function: the diff shown is the diff applied.
  A `POST` without `{"confirm": true}` returns `400 confirmation_required`.
- **Idempotent**: once applied, assignments resolve to copies that already carry the target grid, so
  the next plan is empty.
- **A role nobody holds is left out** of the plan.
- **A custom role with the same code is never hijacked**: the copy takes the code
  `<code>_recommended` instead.

The organization settings screen shows a "recommended roles available" banner when the plan is not
empty.

### 8.2 The two reports

| Route | Question it answers |
|---|---|
| `GET organizations/{slug}/inherited-access/` | *Who reads a project without anyone having granted it?* One entry per membership whose organization role still carries `project_access = view` through the permissive `member` template, with the projects reached. `POST` (optional `membership_ids`, otherwise all) switches those memberships to `member_scoped`, recording an `org_membership.changed` event each. **Organization owners and admins are always skipped**: removing their access would lock the administrators out. Guarded by `org_members` (`manage` to revoke). |
| `GET organizations/{slug}/access-review/` | *Who has what, and why?* One row per (user, target, module) with the verbs and a `source` column — `role`, `organization`, or **`inherited`** for access nobody granted deliberately. `?export=csv` for auditors. Guarded by **`org_audit: view`**, so an `auditor` can produce it without being able to change anything. |

The export is **deterministically sorted**: two exports of an unchanged organization are byte-for-byte
identical, hence diffable from one quarter to the next. The parameter is `?export=csv`, not
`?format=csv`: DRF reserves `format` for content negotiation and would answer 404 before reaching the
view.

---

## 9. Audit trail (`apps/audit`)

One flat, append-only table, `AuditEvent`, written through `apps.audit.services.record()`, which
**never raises** (an audit write failure is logged at ERROR, it never turns a successful request into
an error).

Events emitted by the authorization layer:

`role_profile.created` · `role_profile.updated` (with the **grid diff**) · `role_profile.deleted` ·
`project_role.granted` · `project_role.revoked` · `org_membership.changed` · `authz.denied` (module,
verb, path) · `superuser.access` (break-glass, once per request).

Each event carries: actor (plus an `actor_label` snapshot that survives account deletion),
organization (derived from the project when not given), project, target type/id/label, a `metadata`
JSON (never a secret, password or token), the source IP (left-most `X-Forwarded-For` entry), and a UTC
timestamp. The `event` column is a free `CharField`, so other parts of the platform can add event
names without touching the model.

Exposed at `GET organizations/{slug}/audit/` (`org_audit: view`) and in the organization settings
audit-log panel.

---

## 10. Design constraints

- **No per-object permissions, no per-user exceptions.** "Give this person one more module on this
  project" is answered with a **project-scoped `RoleProfile`**, not an exception table of
  `(user, project, module)` rows — an exception table makes an access review a per-person
  investigation instead of "here are the roles and who holds them". "Restrict access to *this*
  datasource" is handled at the project level: two data perimeters = two projects.
- **No deny.** Everything is additive (§4).
- **The frontend decides nothing.** It reads a grid already resolved by the server; no matrix is
  replayed client-side, so client and server rules cannot drift apart.
- **No cross-request cache** of grids (§4).

---

## 11. API surface

### Consumption

| Method | Route | Permission | Returns |
|---|---|---|---|
| GET | `projects/{id}/my-permissions/` | Any access to the project | `{modules: {catalog: ["view","run"], …}, roles: ["analyst"], source}`. **404 if the grid is empty** — returning an empty grid would confirm the project exists. |
| GET | `organizations/{slug}/my-permissions/` | Organization member | Same shape, organization modules |
| GET | `authz/catalog/` | Authenticated | Modules by scope **in sidebar order**, plus the five verbs with their labels. Served by the API so a module added in Python becomes configurable without a frontend release. |

`source` tells the user *why* they have access: `role` (an explicit project role), `organization`
(implicit access from the organization role) or `superuser`.
`ProjectSerializer` carries `my_permissions` **next to** `my_roles`: the shell builds the sidebar
without a second round trip, and the role stays the label an administrator recognises.

### Role administration

| Method | Route | Permission | Notes |
|---|---|---|---|
| GET | `organizations/{slug}/role-profiles/` | `org_members: view` | Builtin templates **and** the organization's roles, merged |
| POST | `organizations/{slug}/role-profiles/` | `org_members: manage` | `{clone_from, name, code}` — always a clone |
| GET/PATCH/PUT/DELETE | `organizations/{slug}/role-profiles/{id}/` | `org_members: manage` for writes | Builtin → **403 `role_profile_builtin`**; delete of an assigned profile → **409 `role_profile_in_use`** with `assignment_count` |
| GET/POST/PATCH/PUT/DELETE | `projects/{id}/role-profiles/[{id}/]` | `project_settings` (`manage` for writes) | Same, project scope; the list also offers the organization's project-scoped roles, which are assignable there |
| GET / POST | `organizations/{slug}/role-profiles/recommended/` | `org_members` (`manage` to apply) | §8.1 |
| GET / POST | `organizations/{slug}/inherited-access/` | `org_members` (`manage` to revoke) | §8.2 |
| GET | `organizations/{slug}/access-review/[?export=csv]` | `org_audit: view` | §8.2 |
| GET | `organizations/{slug}/audit/` | `org_audit: view` | §9 |

Assignment routes (`projects/{id}/members/`, `organizations/{slug}/members/`) accept `role_profile`
in addition to `role`. Changing *who* holds which existing role requires `edit` on the members module
(`org_members` / `project_settings`); changing *what a role means* requires `manage`. An
administrator can move people between roles without being able to widen those roles.

Cross-tenant safety: cloning a profile whose id is not in the caller's visible list returns **404**
(otherwise the endpoint would confirm another tenant's role exists); assigning a profile from
another organization is refused with **400**.

`config/exceptions.py` lets an exception add machine-readable fields through `extra_fields`, merged
into the `{detail, code}` response — that is how the 409 carries the assignment count.

---

## 12. Frontend

| Piece | What it does |
|---|---|
| `hooks/usePermissions.ts` | `useProjectPermissions(projectId)` / organization equivalent → `can(module, action)`. The single accessor; no hard-coded role comparison elsewhere. While the grid loads, `can` answers `false`. |
| `types/authz.ts` | `PermissionGrid`, `AuthzModule`, `AuthzAction`, and the pure `can()` helper |
| `project-sidebar.tsx` | Each entry carries its module; entries without `view` are removed, and a section disappears when none of its entries survive |
| `lib/auth/require-module.ts` + one `layout.tsx` per module route segment | Server-side guard: typing the URL of a module the caller cannot see renders the **404 page**, not a crash. Placed at the segment level, it covers every nested route (a datasource detail, a document, an agent run). |
| Organization settings → **Roles** tab (`components/roles-tab.tsx`) | The grid: modules × five verbs, checkboxes. Builtins are read-only with a "Duplicate" button. Also used in project settings for project-scoped roles. |
| `components/recommended-roles-banner.tsx` | Shown when the recommended-roles plan (§8.1) is not empty; displays the diff before applying |
| Organization settings → **Access review** tab (`settings/access-review-tab.tsx`) | The access-review table, filterable, CSV export, and the inherited-access report |
| `components/audit-log-panel.tsx` | The organization audit log |
| `settings/members-table.tsx` (organization **and** project) | The role picker lists templates and custom roles, grouped. `lib/utils/role-options.ts` translates the single picker into the two columns: a template writes `role=<code>` with a null profile, a custom role writes `role_profile=<id>`. Multi-role: several rows for the same person. |

**Frontend rule, without exception**: a button whose action is forbidden is **absent**, not disabled.
A greyed-out button advertises a capability that is refused — both a disclosure of structure and a
pointless frustration.

---

## 13. Tests

- **Resolver** (`apps/authz/tests.py`): union of two roles; organization owner/admin with
  `project_access = full` gets the full grid on a project where they have no `UserProjectRole`;
  `auditor` gets `view` only until given a project role, then gets that role's grid (union, never a
  cap); `billing` gets an empty grid → 404; `member_scoped` without a project role → empty grid;
  implications applied on read and on write; a `role` string with no matching template contributes
  nothing and raises nothing; bounded query count regardless of how many roles are held.
- **Verb resolution**: the precedence order of §5.1, including `required_action_map` winning over
  everything.
- **HTTP permissions** (per app): role without `view` → 404, `view` without `edit` → 403 on `POST`;
  generation endpoints refuse `edit`-without-`run`; approval endpoints refuse `edit`-without-`approve`;
  connection changes refuse `edit`-without-`manage` (`ConnectionNeedsManageTests`), and secrets are
  never returned on read.
- **Every recommended role can open its projects**: a test replays the recommended project roles
  against `/projects/{id}/` (read open to any access, write still needs `project_settings: edit`).
- **Profiles API** (`apps/authz/test_api.py`): builtin PATCH → 403; delete of an assigned profile →
  409 with the count; a clone copies its source's grid and records its origin; cloning another
  organization's role → 404; assigning another organization's role → refused.
- **Hardening** (`apps/authz/test_hardening.py`): the new templates behave as described (an analyst
  never sees a connection string, a reviewer approves without writing, billing reaches no project, an
  auditor manages nothing); plan computed without writing, `confirm` required, idempotence, unused
  roles skipped, no hijacking of a same-coded custom role, applying is audited; owners/admins spared
  by the inherited-access revocation; deterministic, auditor-producible access review.
- **Completeness**: `EveryViewDeclaresItsModuleTests` (§5.5).
- **Isolation**: the cross-organization tests run unchanged against the resolver.
- **Frontend**: sidebar filtering (a module removed from the grid disappears, an empty section
  disappears), role ↔ profile translation, recommended-roles banner; Playwright e2e on the module
  guards.

---

## 14. Known limitations

- **`approve` has three dedicated endpoints only.** Elsewhere, validating is a `PATCH` of a `status`
  field on the same endpoint as editing (accepting a table's `ai_description`, validating a KPI,
  accepting a `DocInsight`, validating a `TableRelation`). The verb cannot be enforced there without
  splitting the route, so the `reviewer` role is richer on paper than in practice for those objects.
- **Some `GET`s read live client data with `view` only** — `SchemaPreviewView` opens a live
  connection. Moving such reads to `run` would be a tightening.
- **The organization project list** (`GET organizations/{slug}/projects/`, `org_projects: view`)
  returns every project of the organization; opening one still requires access to it (404 otherwise).
- **`org_billing`** is modelled but has no endpoint.
- The **Legacy workflow read** exception of §5.4 remains.
- **Deleting an organization** must detach `role_profile` assignments first (§3.2).

## Not yet implemented

- Plan entitlements (a "your plan does not include this" `403 plan_limit` filter evaluated before
  the role check) and billing — see [`ROADMAP.md`](./ROADMAP.md).
- Organization invitations carrying a `role_profile`.
- MFA, SSO/SAML, SCIM provisioning mapped onto role profiles.
