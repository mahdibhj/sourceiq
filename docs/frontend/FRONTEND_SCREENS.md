# Frontend Screens — SourceIQ

> Screen-by-screen inventory of the Next.js frontend, one section per screen of the project navigation (see [`ARCHITECTURE.md`](../ARCHITECTURE.md) and [`BACKEND_FUNCTIONALITIES.md`](../backend/BACKEND_FUNCTIONALITIES.md)), following the structure defined in [`FRONTEND_ARCHITECTURE.md`](./FRONTEND_ARCHITECTURE.md). SourceIQ — *"Understand your data before building anything."* — is a platform-agnostic data-source intelligence tool: it connects to a source, discovers and profiles it, analyses its relationships, rules and lineage, and documents it. It targets no warehouse platform and deploys nothing.
>
> Everything below describes what the code does. Screens and components that do not exist yet are listed in [Not yet implemented](#not-yet-implemented) at the end.
>
> Design direction: **Snowsight-inspired** (Snowflake's web UI) — calm, data-dense, light-first.

---

## 0. Design System

### 0.1 Layout shell

Two shells, chosen per route by `app/(app)/layout.tsx` (details in §1.3):

| Region | Behavior |
|---|---|
| **Top bar** (`AppHeader`) | Every route outside a project: logo + "SourceIQ" wordmark, the `Organizations / Org / Project` breadcrumb, "Sign out" |
| **Project sidebar** (`ProjectSidebar`) | Every route inside a project: a full-height, collapsible left sidebar that merges the org/project breadcrumb, the section navigation and sign-out, replacing the top bar |
| **Main canvas** | The page. Explorer-style screens (Schema Explorer, SQL Intelligence) use a **tabbed canvas** — each opened object (a table, a datasource dashboard, a query worksheet) opens as a tab, like Snowsight worksheets |
| **Drawer** (right, slide-in) | Detail/edit forms (datasource, column, KPI, insights) open over the canvas rather than navigating away |

### 0.2 Visual language

Tokens are CSS custom properties in `app/globals.css`, with a dark-mode override.

| Token | Value / intent |
|---|---|
| Background | `#FFFFFF` (light), `#14151A` (dark) |
| Primary accent | Snowflake blue `#29B5E8` — primary buttons, active nav state, links, focus rings |
| Secondary accent | Deep navy `#11567F` |
| Neutrals | Cool gray scale (`--muted #F5F7FA`, `--muted-foreground #6B7280`, `--foreground #1F2933`, `--border #E5E9F0`) |
| Status colors | Success `#1FA060`, Warning `#E8A72B`, Error `#D64545`, Info (primary blue) — used consistently as **status pills** |
| Typography | Geist Sans for UI text, Geist Mono for SQL/code/IDs, Space Grotesk for the brand wordmark |
| Corners | 8px radius on cards/inputs/buttons, smaller on pills |
| Elevation | Flat by default; one subtle shadow level for popovers/drawers/modals |
| Density | Compact table rows, generous form spacing — dense where data lives, airy where decisions are made |
| Scrollbars | The shared shell's `<main>` and the shared `Drawer` body use the themed thin `modern-scrollbar` (`globals.css`, recoloured from the light/dark palette). The rendered document in the Documentation preview restates the same rule for itself (`document.html`) |
| Cursor | Pointer on everything clickable. Tailwind v4's preflight sets `cursor: default` on `<button>`, so one rule in `globals.css` covers `button`, `[role="button"]`, `[role="tab"]`, `summary`, `label[for]` and `select`. **Disabled controls keep the arrow.** Backdrops (plain `<div>`s that dismiss a modal) are not controls and are untouched. The rule lives in `@layer base`: unlayered CSS would override the `cursor-not-allowed`/`cursor-grab` utilities some components carry, while inside `base` it beats the preflight rule and Tailwind's `utilities` layer still wins over it |

### 0.3 Shared components (`components/ui/`)

| Component | Notes |
|---|---|
| `Button` | Variants: primary (solid blue), secondary (outline), ghost, destructive (red) |
| `Input`, `Select`, `Checkbox` | Form primitives, themed to the tokens above |
| `StatusPill` | Colored badge for `status`/`connection_status`/`extraction_status`/readiness enums across all domains (tones: neutral, info, success, warning, error) |
| `Tabs` | Section-level and canvas-level tab switching |
| `SortableTabs`, `SortableRows`/`SortableRow` | dnd-kit drag-reorder primitives (KPI domains and rows, documentation outline) |
| `Drawer` | Right-side slide-in for create/edit forms and detail views; closes on ×, Escape or backdrop click |
| `Dialog` | Modal — confirmations, destructive-action prompts, small create forms |
| `Stepper` | Multi-step flows (new project wizard) |
| `BarChart` (`bar-chart.tsx`) | Horizontal bar list used by the Overview's breakdown panels (§3.3) |
| `table-sort.tsx` | `useTableSort` / `<SortableTh>` / `sortRows` — sortable column headers (below) |
| `json-table.tsx`, `markdown-content.tsx` | Render JSON results and Markdown text |

Screen-specific components (catalog tree, column drawer, SQL result grid, CodeMirror editor, graph canvas…) live next to their route.

**Sortable table columns — every project data table.** Column headers are click targets: **asc → desc → unsorted**, with an arrow on the active column (faint on hover elsewhere) and `aria-sort` on the `<th>`. One shared primitive, `components/ui/table-sort.tsx` — see `FRONTEND_ARCHITECTURE.md` §6 for why it's a hook + a `<th>` rather than a `DataTable` component, and for the sort semantics (sorts the underlying value not the rendered cell, stable, blanks last in both directions, `numeric` string collation).

The sort is a **view overlay only** — never persisted, never sent to the backend:
- On **Business Rules & KPIs** (§10), whose row order is itself a saved per-user preference (`ProjectUiOrder`), an active sort takes precedence over the stored order and **suspends drag** (grip greyed, tooltip says why). Clearing the sort restores the saved order untouched; a drop never persists an order the user didn't arrange.
- **AI Logs** (§3.4) is server-capped (`total > logs.length`), so a sort reorders the returned slice, not the full log — the "Showing N of M" footer says so.

Not applied to: SQL Intelligence's `ResultGrid` (row order is the query's own `ORDER BY`, columns are dynamically typed and the sample is server-truncated at 1000 rows), `json-table.tsx`, rendered Markdown tables, and the organization-level tables (members, access review, roles, audit log).

---

## 1. Cross-cutting screens

### 1.1 Login — `/login`

| Component | Type | Purpose |
|---|---|---|
| Logo + tagline | Static section | Branding |
| Username field | Input | Credential entry |
| Password field | Input (masked) | Credential entry |
| "Sign in" button | Button (primary) | Submit login |
| Error banner | Alert | Invalid credentials feedback |
| "Create an account" link | Link | Navigate to register |

### 1.2 Register — `/register`

| Component | Type | Purpose |
|---|---|---|
| Username / email / password / confirm-password fields | Input group | Account creation |
| "Create account" button | Button (primary) | Submit registration |
| "Already have an account?" link | Link | Navigate to login |

### 1.3 App shell / layout — all `(app)` routes

`app/(app)/layout.tsx` (a client component) matches the pathname against `/orgs/[slug]/projects/[id](/...)`:

- **Outside a project** (`/orgs`, `/orgs/[orgSlug]/projects`, `/orgs/[orgSlug]/projects/new`, `/orgs/[orgSlug]/settings`, `/origin-systems`) — the top bar (`components/app-header.tsx`): logo **+ "SourceIQ" wordmark**, a divider, then the `Organizations / Org / Project` breadcrumb (left), "Sign out" (right). Logo and wordmark are **one** link to `/orgs`, as in the sidebar; the wordmark is branding, not a breadcrumb crumb — the trail starts at "Organizations", hence the divider. Super users also see an "Origin systems" link (§13).
- **Inside a project** (`/orgs/[orgSlug]/projects/[projectId]/**`) — the top bar is replaced by `ProjectSidebar` (`.../projects/[projectId]/project-sidebar.tsx`), a full-height left sidebar rendered by the `[projectId]` layout alongside `<main>`:

| Component | Type | Purpose |
|---|---|---|
| Logo + wordmark | Link → `/orgs` | Branding (`public/sourceiq-logo.svg` + "SourceIQ"), top of sidebar (hidden when collapsed) |
| Collapse toggle | Icon button (36px square, outlined) | Toggles the sidebar between full width (250px) and an icon-only rail (68px, hover tooltips per item); persisted to `localStorage`. `CollapseIcon` draws a panel bar with the chevron on either side, keeping the same gap in both states |
| Org breadcrumb | Link → `/orgs/[orgSlug]/projects` | One level up, out of the project |
| Project name + settings gear | Text + icon link → `.../settings` | The project heading. The gear needs `project_settings: view` |
| Section nav — see the order below, filtered by permission | Icon + label links, uppercase section labels (hidden when collapsed), one soft-highlighted active state | A small **Beta** badge after Agents Studio marks the AI Insights section as experimental — it ships ahead of the rest of the product's maturity (the autonomous agents of [`AUTONOMOUS_AGENT.md`](../AUTONOMOUS_AGENT.md) especially). Nav only (hidden when collapsed): the link's accessible name and the page heading stay "Agents Studio" |
| Sign out | Icon button, sidebar footer | Sign out |
| Page scroll area (`<main>`) | `modern-scrollbar` | Themed scrollbar, same as every inner panel |

**Section nav, in order** (label → route under `.../projects/[projectId]`, permission module):

| Group | Item | Route | Module |
|---|---|---|---|
| *(untitled)* | Overview | project root | `dashboard` |
| **Explore** | Data Sources | `/datasources` | `datasources` |
| | Discovery | `/discovery` | `catalog` — source vs catalog, introspect a selection (§5bis) |
| | Schema Explorer | `/catalog` | `catalog` |
| | Data Profiling | `/profiling` | `catalog` — profiling coverage and actions (§5ter) |
| | Quality & Integrity | `/quality` | `catalog` |
| | Relationships | `/relationships` | `catalog` |
| | Data Lineage | `/lineage` | `catalog` |
| | Knowledge Graph | `/graph` | `catalog` (§8bis) |
| **Analyze** | SQL Intelligence | `/sqldev` | `sqldev` |
| | Business Rules & KPIs | `/kpis` | `kpis` |
| | Documentation | `/documentation` | `documentation` |
| **AI Insights** | Agents Studio (Beta badge) | `/agents-studio` | `agents_studio` |
| | Agents Workspace | `/agents-workspace` | `agents_workspace` |

Discovery and Data Profiling are project-wide screens: Discovery compares every source's object listing with the catalog and introspects a selection; Data Profiling shows coverage across all tables and runs profiling. Both reuse the catalog endpoints, and Schema Explorer's per-datasource picker and dashboard offer the same actions per datasource. API endpoint discovery (OpenAPI/`$metadata` proposals) is in Data Sources (§4.2bis). Settings is not a nav item: it's the gear next to the project name (module `project_settings`). Some routes keep short internal names (`/catalog` for Schema Explorer, `/sqldev` for SQL Intelligence, `/kpis` for Business Rules & KPIs). Browser tab titles follow the nav labels (`components/document-title.tsx`: "Schema Explorer · Project", "Overview · Project", …).

**The sidebar is filtered by permission.** Each nav item declares its `module` and is kept only if `can(permissions, module, "view")`; an entry the caller cannot `view` is **absent, never greyed out** — a greyed entry advertises a feature that will be refused and discloses the project's shape. A section whose items are all filtered out disappears with its title; the settings gear follows the same rule. The grid is resolved **server-side** and carried on `project.my_permissions`, so the shell needs no extra round trip and the frontend never re-derives the matrix ([`ROLES_AND_PERMISSIONS.md`](../ROLES_AND_PERMISSIONS.md)). Each route's `layout.tsx` also guards its module (`requireProjectModule`), so a hand-typed URL 404s exactly like a hidden nav entry.

**A screen can ask the shell to step aside.** `stores/app-chrome.ts` (`useAppChromeStore.sidebarHidden`) makes `ProjectSidebar` render `null`; the screen that sets it must reset it on unmount, or the app is left with no navigation. Used only by SQL Studio mode (§9.4), which is full-viewport. It is a Zustand store rather than a prop because `ProjectSidebar` is rendered by the `[projectId]` server-component layout and the screens are client components several routes below it.

The shell is a flex layout (`<div className="flex h-screen"><ProjectSidebar /><main className="flex-1 overflow-y-auto p-6">...</main></div>`), so pages that fill the viewport use `h-full` rather than a hard-coded `calc(100vh - …)` offset.

### 1.4 Error screens

| Screen | Components |
|---|---|
| 404 Not Found (`app/not-found.tsx`) | "Page not found" message ("doesn't exist, or you don't have access to it") and a "Back to home" link to `/orgs`. A project or module the caller cannot `view` answers 404 too, so the same screen covers both cases |

---

## 2. Organizations — `/orgs`

### 2.1 Organization list — `/orgs`

| Component | Type | Purpose |
|---|---|---|
| Search input ("Search organizations…") | Input | Client-side filter |
| Organization cards | Card grid | One card per organization (`name`, `plan` pill) |
| Plan `StatusPill` | Badge | free / pro / enterprise |
| "New organization" button | Button (primary) | Opens the create drawer |

### 2.2 Create organization — Drawer

| Component | Type | Purpose |
|---|---|---|
| Name field | Input | `Organization.name` |
| Slug field | Input | `Organization.slug` |
| Plan selector | Select | free / pro / enterprise |
| "Save" / "Cancel" buttons | Button group | Submit / dismiss |

### 2.3 Organization settings — `/orgs/[orgSlug]/settings`

| Component | Type | Purpose |
|---|---|---|
| Tabs: General / Members / **Roles** / **Access review** | Tabs | Section switch. **Roles** appears with `org_members: view`, **Access review** with `org_audit: view` |
| **General tab**: name, slug, plan, danger zone (deactivate / reactivate organization) | Form + Dialog | Org-level edits — editable with `org_settings: edit` |
| **Members tab**: members table (user, role, joined date, row actions) | Table | `OrganizationMembership` list |
| "Invite member" button | Button (primary) + Dialog | Add an `OrganizationMembership` (user + role) — needs `org_members: edit` |
| Role `Select` per row | Select | One control, grouped **platform templates** then **custom roles**. It writes either the legacy `role` column or `role_profile`; `lib/utils/role-options.ts` owns that translation so no screen re-implements it |
| "Remove member" action | Icon button + confirm Dialog | Delete membership |
| **Roles tab** (`components/roles-tab.tsx`) | Two panes | Left: the role list, split *Platform templates* / *Custom roles*. Right: the **module × verb grid** — one row per module (in sidebar order, served by `GET /authz/catalog/`), one column per verb (view / edit / run / approve / manage), checkboxes |
| Grid checkboxes | Checkbox | Editable only with `org_members: manage` — a rung above `edit`, so an admin can move people between existing roles without being able to widen what those roles mean. Templates are always read-only |
| "Duplicate" button | Button + Dialog | The only way to create a custom role: a grid is never built from nothing. The copy starts identical, then diverges |
| "Access to projects" `Select` (organization-scoped roles only) | Select | `none` / read-only on every project / full access on every project (`project_access`) |
| "Delete" button | Button + confirm Dialog | 409 when the role is still held; the dialog states how many assignments block it |
| **"Recommended roles available" banner** (`components/recommended-roles-banner.tsx`) | Banner + diff Dialog | Appears only when something would actually change, and only for someone who could apply it. The dialog shows the **diff computed by the server** — per role, which modules move and how many people hold it — before anything is written. Applying clones each role into the organization and repoints its assignments; the platform templates are never edited, so the default baseline stays comparable |
| **Access review tab** (`access-review-tab.tsx`) | Three panels | **Inherited access**: the people who read a project without holding a role on it, with the projects they reach and a Revoke action per person or for all (owners/admins excluded). **Access review**: one row per (user, target, module) with a `source` column — `inherited` is pilled in `warning` because it marks access nobody granted on purpose — filterable by text and by source, plus a Download CSV link (a plain `<a>` to the BFF route `/api/organizations/{slug}/access-review/export`, which forwards `?export=csv` to the API with the session's JWT; `org_audit: view` is enforced by the backend). **Audit trail** (`components/audit-log-panel.tsx`): the events, filterable by kind and actor, each summarised in a sentence. Read-only at every layer |

---

## 3. Projects — `/orgs/[orgSlug]/projects`

### 3.1 Project list — `/orgs/[orgSlug]/projects`

`projects-list.tsx`:

| Component | Type | Purpose |
|---|---|---|
| Search input ("Search projects…") | Input | Client-side filter by name |
| Project card | Card grid (`sm:grid-cols-2` → `lg:grid-cols-3`), whole card links to the Overview | Name, status pill, description (2 lines), owner |
| Status `StatusPill` | Badge | draft / active / archived |
| "New project" button | Button (primary) → `/orgs/[orgSlug]/projects/new` | Opens the creation wizard |

### 3.2 New project wizard — `/orgs/[orgSlug]/projects/new` (`Stepper`)

`new-project-wizard.tsx`, two steps:

| Step | Components |
|---|---|
| 1. Details | Name field (≥ 2 characters to continue), description textarea, "Continue" |
| 2. Review & create | Summary panel (name, description), "Back" / "Create project" (primary) → redirects to the new project's Overview |

### 3.3 Overview (project dashboard) — `/orgs/[orgSlug]/projects/[projectId]`

The project's landing page. `ProjectDashboardPage` is a server component (direct `apiFetch`) fetching the project and its stats in parallel.

| Component | Type | Purpose |
|---|---|---|
| Description + status pill | Header row | `Project.description` ("No description" when empty) and `Project.status` |
| Stat tiles row | 8 clickable stat tiles (`grid-cols-2` → `sm:grid-cols-3` → `lg:grid-cols-4`), `aria-pressed` | One number per step of the Connect → Discover → Profile → Analyze → Explore → Document journey — see the table below. Backed by `GET /api/v1/projects/{id}/dashboard/` (`ProjectDashboardView`, `apps.projects.views`): plain `COUNT`/`SUM` queries |
| Breakdown chart panels | Horizontal bar list (`components/ui/bar-chart.tsx`), a stack of panels below the tile row | Clicking a tile reveals its breakdown **above** the panels already open (newest first) — panels accumulate so several breakdowns can be compared. Each panel has a `−` button (`aria-label="Hide {chart title}"`) that hides it and un-presses its tile; clicking an open tile closes it the same way. All-time totals. "No data yet." when every bar is 0 |

| Tile | Counts | Breakdown panel (title → grouping) |
|---|---|---|
| Datasources | `DataSource` rows of the project | **Source tables per datasource** — table count per datasource, largest first |
| Source tables | Every introspected `DsTable` | **Source tables by documentation status** — `DsTable.documentation_status`, zero-filled across not_started/draft/ready in enum order |
| Profiled tables | Tables with stored profiling | **Profiled tables per datasource** — every datasource listed, 0 included |
| Relationships | `TableRelation`s whose source column sits in the project | **Relationships by review status** — Validated / Pending review |
| Documented insights *(hint: "Extracted from client documentation")* | `DocInsight`s of the project's datasource documents, rejected excluded | **Documented insights by kind** — `DocInsight.kind`, zero-filled |
| Approved KPIs | `validated`, non-archived `ProjectKpi`s | **Approved KPIs by domain** — `KpiDomain.name`, only domains with ≥ 1 approved KPI |
| Final SQL queries | `final`, non-archived `QueryExec`s | **Query execs by status** — the full status funnel (draft/generated/final/failed) of non-archived worksheets, wider than the tile's own `final` filter |
| Tokens consumed (formatted `/1_000_000`, e.g. "3.42M") | `prompt_tokens + completion_tokens` over the project's `LLMCallLog` | **Tokens consumed** — one of 4 dimensions via `?dimension=`, a toggle row in the panel header (defaults to *By task*): task (`LLMCallLog.task_name`, present-only), provider (zero-filled claude/chatgpt/azure_openai), user (`triggered_by__username`, null shown as "System"), status (zero-filled success/failure) |

`DashboardStatTiles` (client component, `dashboard-stat-tiles.tsx`) owns the tile grid and `openTiles: DashboardTile[]` state. Each open tile mounts a `<DashboardBreakdownPanel>` fetching through `useDashboardBreakdown(projectId, tile, dimension?)` (`hooks/useProjects.ts`) → `GET /api/v1/projects/{id}/dashboard/breakdown/{tile}/` (`ProjectDashboardBreakdownView`). Both endpoints require `dashboard: view`. Breakdowns are computed on demand per click, not bundled into the stats payload, since each needs a grouped query the Overview has no reason to pay for on every load. The stats view reads across `datasources`/`catalog`/`knowledge`/`kpis`/`sqldev`/`llm` from `projects` — a documented, read-only aggregator exception to the usual dependency direction ([`ARCHITECTURE.md`](../ARCHITECTURE.md)).

Two shared helpers back most breakdowns (`apps/projects/views.py`): `_choice_breakdown(queryset, field, choices)` for the zero-filled enum breakdowns (fixed bar set, enum-declared order, comparable run to run) and `_free_text_breakdown(queryset, field, empty_label)` for the present-only free-text ones (domain name, task name, username).

**Chart form:** a horizontal bar list, not a column chart — category labels (datasource names, domain names, task names, usernames) are variable-length and sometimes long, which a column chart would force into rotated or truncated labels. Single hue throughout (`bg-primary`) since each panel is one series, with the value shown as a direct label beside its bar rather than behind hover. Bar height 16px.

The project settings gear lives in the sidebar header (§1.3), on every project screen.

### 3.4 Project settings — `/orgs/[orgSlug]/projects/[projectId]/settings`

| Component | Type | Purpose |
|---|---|---|
| Tabs: General / Members / AI / Roles / AI Logs | Tabs | Section switch |
| **General**: name, description, status select; danger zone "Archive project" with confirm Dialog | Form | `Project` fields; archiving sets `Project.status = archived` |
| **Members**: table (user, role, added date) | Table | `UserProjectRole` list |
| Role select per row | Select | One control, grouped **platform templates** (owner / admin / architect / sql_dev / analyst / ai_engineer / reviewer / viewer) then **custom roles**; `lib/utils/role-options.ts` owns the mapping onto the two underlying columns. A person can hold several roles — their permissions are the union |
| "Add member" button | Button + Dialog | Assign a new `UserProjectRole` |
| **AI**: one row per provider (Claude, ChatGPT, Azure OpenAI) — API key input (write-only, never redisplayed), model override (Azure OpenAI shows Endpoint / Deployment / API version instead), active toggle, "configured"/"not configured" pill | Form rows | `LLMProviderConfig` — writing needs `project_settings: manage`; readers see whether a provider is configured, never the key. See [`AZURE_OPENAI.md`](../AZURE_OPENAI.md) |
| **Roles**: the same two-pane screen as the organization's (`components/roles-tab.tsx`), in project scope | Two panes | Administers the roles that exist **only inside this project** — "give this person one more module, just here" without a per-user exception table. The organization's roles are listed too because they are assignable here, read-only with a note: editing one from a project would change it for every other project. Requires `project_settings: manage` |
| **AI Logs**: table (when, task, scope, provider/model, tokens, duration, triggered by, status), row click → prompt/response detail `Dialog` | Table + Dialog | `LLMCallLog` — read-only, for cost/reliability analysis |
| — Filter row: From/To date, Task, Provider, By, Status, "Clear filters" | Inputs + Selects, re-fetch on change | Task/By options come from `GET .../llm-logs/filter-options/` (real distinct values); Provider/Status are fixed enums |
| — Scope cell: resolved element name (e.g. `public.orders`, a KPI name, a worksheet), not `scope_type #scope_id` | Link (`target="_blank"`) when resolvable, plain text when not | `LLMCallLog.scope_name`/`scope_url`, resolved server-side (`apps/llm/scope_resolver.py`) from the target row at read time. Opens the owning screen in a new tab — Schema Explorer (`?openTable=`/`?openDatasource=`, plus `&openDocument=` for a client-documentation document), Business Rules & KPIs (`?openKpi=`), KPI documents (`?openDocument=`), SQL Intelligence (`?openQueryExec=`), or an Agents Studio workflow; each of those screens reads its query param on mount. Falls back to `scope_type #id (deleted)` text when the target row no longer exists |

---

## 4. Data Sources — `/.../datasources`

### 4.1 Datasource list — `/.../datasources`

| Component | Type | Purpose |
|---|---|---|
| Table: name, db type (logo + name), host, connection status, actions | Table (sortable) | `DataSource` list. Host column is `host:port` for a database, the base URL's host for an API |
| Connection `StatusPill` | Badge | untested (gray) / ok (green) / failed (red) |
| **AI data exposure `StatusPill`** | Badge (info tone) | "No sample rows" or "Structure only", next to the connection pill — **shown only when the level isn't `full`**, so the restricted connections stand out. Set in the drawer (§4.2), explained in [`DATA_FLOW.md`](../DATA_FLOW.md) §4 |
| "New datasource" button | Button (primary) | Opens the datasource drawer. **Shown only with `datasources: manage`**: creating a datasource defines a connection and its secret. Without `manage`, the Edit drawer replaces the source picker, connection fields and "Test connection" with a sentence saying the connection needs the Manage permission, and saves only the name and the AI data exposure ([`ROLES_AND_PERMISSIONS.md`](../ROLES_AND_PERMISSIONS.md)) |
| Row actions | Buttons | **Test** (connection test, updates the pill), **Edit** (drawer), **Endpoints** (API datasources, §4.2bis), **Delete** (confirm Dialog) |

### 4.2 Add/Edit datasource — Drawer (`datasource-drawer.tsx`)

The drawer asks one question at a time, and each answered step collapses onto its answer:

| Step | Shows | Reveals the next when |
|---|---|---|
| **1. Source** (`source-picker.tsx`) | **The family first** — two large cards, *SQL database* ("A host, a port and a read-only user…") and *API* ("A base URL and its authentication…") — then that family's connectors (PostgreSQL / SQL Server, or REST API / OData), each with a one-line hint. Both groups are real `radiogroup`s: arrow keys, Home/End, one roving tab stop | A connector is picked. A family holding a single connector selects it and skips the second question |
| **2. Connection** | `sql-connection-fields.tsx` (host/port/database/schema/user/password, port pre-filled from `DBType.default_port`) **or** `api-connection-fields.tsx` (§4.2bis). "Test connection" and its result banner live inside this step | **The test succeeds** (it carries the user to step 3), or "Continue" is pressed. A connection is never *required* to be tested — the footer then reads "Not tested yet — you can save anyway." |
| **3. Name & AI exposure** | The Name field, **pre-filled from the connection** (a database's host, an API base URL's hostname — "Taken from the connection — change it to anything you like"), and the AI data exposure cards | — |

A step still out of reach is **shown dashed and dimmed, never hidden** (the form's length is never a surprise); a finished step collapses to one row with a green check, its answer (`Database · PostgreSQL`, `db.example.com:5432/sales`) and a "Change" affordance that reopens it without losing anything; **Edit mode opens with all three steps expanded**. Without `manage` there are no steps: the permission sentence, then the Name and AI exposure fields. `Save` stays disabled until the form can be saved. The step shell is `form-step.tsx`.

| Component | Type | Purpose |
|---|---|---|
| Source picker (family cards → connector cards) | Two `radiogroup`s of cards | `DBType`, chosen in two questions. On an existing datasource the other family is disabled — a datasource can't switch between a database and an API |
| Host / port / database / schema fields | Input group | Connection details |
| Username / password fields | Input group (password masked) | Credentials (encrypted at rest, write-only) |
| **Name field** | Input | Pre-filled from the connection, freely editable — a *default*: it stops suggesting once the field is typed in, like the pre-filled port. Never applied to an existing datasource |
| **"AI data exposure" fieldset** — *Full* / *No sample rows* / *Structure only* | Radio cards | How much of this database's real data may appear in a prompt (`DataSource.llm_data_exposure`). Placed below the connection fields because it is a decision about the database, not a connection detail — and the one a client's security review asks about first. Each option states its trade-off. Choosing *Structure only* on an existing datasource shows a warning **before** saving: it also deletes the sample rows and observed values already stored, which only re-profiling brings back. Defaults to *Full*. See [`DATA_FLOW.md`](../DATA_FLOW.md) §4 |
| "Test connection" button | Button (secondary) + inline result banner | Validates before save. The call carries the `project` id; the backend requires `manage` on it, refuses hosts that resolve to a private address (unless listed in `DATASOURCES_ALLOWED_PRIVATE_HOSTS`), rate-limits attempts, and returns a **generic** failure message — the driver's own text, which can name versions and internal hostnames, goes to the server log only ([`SECURITY_REVIEW.md`](../SECURITY_REVIEW.md) C-04, S-04) |
| "Save" button | Button (primary) | Persists `DataSource` |
| **Origin system panel** (edit mode only, `origin-system-panel.tsx`) | Select + dry-run report + Import button | Assign a known source system (e.g. SAP Business One) and import its catalogue documentation from the platform-level reference instead of writing it from scratch. Picking one **previews the match without writing anything**: matched tables/columns and a percentage. A low score shows a warning that *names the likely cause* — e.g. "these tables exist in the reference under schema `dbo`, not `SALES`" — rather than a bare percentage. After importing, it states what was written and that the text landed in the AI-suggested field, so the user's own descriptions are untouched. "Re-import" appears only when the reference has been re-captured since (version comparison); "Remove" unassigns and leaves the imported text in place. Requires an introspected catalogue. See §13 |

### 4.2bis API datasources — drawer and Endpoints panel

[`API_DATASOURCES.md`](../API_DATASOURCES.md). REST and OData are regular `DBType`s (`kind = "api"`).

| Component | Type | Purpose |
|---|---|---|
| **API connection fields** (`api-connection-fields.tsx`), shown instead of host/port/database/user | Inputs + selects | Base URL (*Service root URL* for OData); authentication type (none / API key — header or query parameter / bearer / basic / OAuth2 client credentials / session login) with only that type's fields; the secret, masked, placeholder "Leave blank to keep the stored one" when one is stored (the API only ever says `has_auth_secret`); extra headers as "Name: value" lines; health path (REST only); private CA certificate (collapsed). The detected OData version is shown under the URL on an existing OData datasource |
| "Test connection" on an API | Button + banner | Same test, sent with `api_connection`. An authenticated API asks for the secret to be re-entered first, like the database password |
| **Endpoints panel** (`endpoints-panel.tsx`), opened by the row's "Endpoints" action | Drawer | The endpoints table (group.name, path, pagination type, how many catalogued tables each feeds; Edit / Delete — deleting leaves its tables in the catalog). **Discovery**: *Discover from $metadata* (OData, runs at once) or *Import from OpenAPI* (REST: a URL — relative paths are read on the API with its authentication — or an uploaded JSON/YAML file); proposals come back as a filterable, tickable list, the ones already added disabled, warnings shown above; "Add N selected" creates the ticked ones, all or nothing |
| **Endpoint form** (`endpoint-form.tsx`) | Inline form in the panel | Name and group (they *are* the table and schema names — locked once the endpoint has catalogued tables), path or entity set, records path (REST), fixed query parameters as `key=value` lines, pagination type with only that type's parameters (REST), primary key fields, incremental field, total count path (REST), active flag. **Try** reads the first 20 records of the configuration as typed, saved or not, and shows the tables and columns they'd become (`name (type, key)`), the raw first page (collapsed), pagination hints, and — when the response is an object and no records path was given — the path it found, with a *Use it* button. It states that the values are shown to the user only and never sent to an AI provider |

---

## 5. Schema Explorer — `/.../catalog`

> Where per-datasource introspection, profiling and documentation happen. Tabbed-canvas pattern (opened tables and datasource dashboards as tabs, TanStack Query with a Server-Action `queryFn`, no page navigation per table) — see [`CATALOG_APP.md`](../CATALOG_APP.md) §9.

### 5.1 Schema Explorer — `/.../catalog`

| Component | Type | Purpose |
|---|---|---|
| Secondary sidebar: tree (datasource → schema → table) | Tree | Object navigation. Datasource row: ▸/▾ toggle browses its schemas (each independently expandable to its tables) inline; clicking the name opens a **Datasource Dashboard tab**. A datasource with a single schema auto-expands it |
| Search/filter in tree | Input | Filter by name |
| Readiness `StatusPill` per table (in tree) | Badge | `documentation_status`: not_started (gray) / draft (amber) / ready (green) — see [`DATASOURCE_DOCUMENTATION.md`](../DATASOURCE_DOCUMENTATION.md) §5 |
| "Introspect" button + picker `Dialog` (schema-preview list, checkboxes for all tables, per schema, or individual tables) | Button + Dialog | Reads `GET .../schema-preview/` (no rows created) and lets the user choose exactly which tables to introspect before `POST .../introspect/` runs; unchecking an already-introspected table asks for a second confirmation listing what will be deleted — see `CATALOG_APP.md` §2 |
| Main canvas tabs (one per opened table or datasource dashboard) | Tabs | Multi-table workspace (`stores/catalog-tabs.ts`) |
| Deep links `?openTable={id}` / `?openDatasource={id}` | Query params read on mount | Open the table's (or datasource dashboard's) tab directly. Used by AI Logs scope links (§3.4), Discovery (§5bis), Data Profiling (§5ter), Quality & Integrity (§6), Relationships (§7), Data Lineage (§8), Knowledge Graph (§8bis) and SQL Intelligence's "Source tables read" (§9.3) |
| **Datasource Dashboard tab** — stat tiles (schemas, tables in source, introspected / profiled / not-profiled / empty tables, tables and columns described by AI, total and 100%-null columns, relations detected/acknowledged/pending) + a **Profiling** row (**"Run profiling for all tables"** / **"Run profiling for non-profiled tables"** / **"Delete tables with few rows…"**, destructive, opens a dialog with a live count) | Stat tiles + Buttons | `GET .../dashboard/`, `POST .../profile-all/`, `small-tables-count/`, `delete-small-tables/` — see `CATALOG_APP.md` §9.2 |
| — **AI Documentation** row: "Redescribe everything" checkbox, **"Describe all tables"**, **"Describe all tables' columns"**, and — when AI descriptions are waiting — **"Pending AI Descriptions (N)"** (review dialog) and **"Approve all AI descriptions"** | Checkbox + Buttons | Bulk-runs the **Schema Narrator** across the datasource (skipping already-described tables/columns unless forced); progress shows as the tree's readiness pills and the tiles update while the client polls |
| **Documentation panel** (Datasource Dashboard tab) — drop zone for files, URL field, "Paste text", and a table of attached documents: title + AI summary, type, analysis `StatusPill` (Queued/Reading/Analyzing/Analyzed/Failed), "Useful for" tag pills, insight count with an amber "N to review", Re-analyze / Delete | Panel + Table + Buttons | `GET/POST /api/v1/datasources/{id}/documents/`, `.../documents/from-url/`, `.../documents/from-text/`, `POST /api/v1/ds-documents/{id}/reanalyze/` — see [`DATASOURCE_KNOWLEDGE.md`](../DATASOURCE_KNOWLEDGE.md) §10. Client-side poll after adding a document |
| **Document drawer** — insights grouped by target table/column, each with kind pill, statement, verbatim quote + page reference, confidence, and Accept / Edit / Reject | Drawer + cards | `GET /api/v1/ds-documents/{id}/insights/`, `PATCH /api/v1/doc-insights/{id}/`. A proposed target that didn't resolve is **shown** ("target not recognised: OINV"), not hidden — it usually means the document describes a table nobody has introspected yet |

**API tables.** A child table of an API endpoint (`orders__lines`, split from a nested list of records) shows a `↳` before its name in the tree, titled "Nested in `api.orders`". The table header says which endpoint (and, for a child table, which list inside which table) it comes from, and shows a **"sampled · N records"** badge when its statistics were computed on a sample (`profiling_data.sample_basis`, [`API_DATASOURCES.md`](../API_DATASOURCES.md)). Both read `api_source`, a read-only field of the table list and detail endpoints (null for a database table).

### 5.2 Table detail tab

Header (schema.table, row count or "Not profiled yet", API origin) and three sub-tabs.

**Overview**

| Component | Type | Purpose |
|---|---|---|
| Grain field | Input, placeholder "One row per…" | `DsTable.grain` — the readiness check a human should confirm ([`DATASOURCE_DOCUMENTATION.md`](../DATASOURCE_DOCUMENTATION.md) §5) |
| Business entity / table role / freshness | Input + Selects | `DsTable.business_entity`, `.table_role` (unknown / transaction / event_log / snapshot / reference / bridge), `.freshness` (unknown / real_time / hourly / daily / weekly / static) |
| Description | Textarea | `DsTable.description` — the authoritative, human-owned text |
| AI suggestion panel (`ai-description-panel.tsx`), shown whenever `ai_description` is non-empty | Read-only text + Accept / "Describe table" / "Describe table again" | `DsTable.ai_description` — never overwrites `description` on its own ([`DATASOURCE_DOC_AGENTS.md`](../DATASOURCE_DOC_AGENTS.md) §1). Accepting as-is sets `description_source = generated`; editing first sets `manual` |
| Buttons: "Save changes", "Run profiling", "Describe all columns", "Pending AI Descriptions (N)" (for this table) | Buttons | Save the form; queue profiling / column narration (the tab polls until the task lands); review this table's pending drafts |
| Readiness checklist | Panel | grain set, business key present, relations acknowledged |
| **Documented insights** — "N documented insight(s) from client documentation", expanding to statement + source document/page + validated/unverified | Collapsible list | `GET /api/v1/tables/{id}/doc-insights/` — the same material the Schema Narrator was given, so a reviewer can see what shaped the description |

**Columns**

| Component | Type | Purpose |
|---|---|---|
| Columns table: name (🔑 for primary keys), type, description, profiling | Sortable table, click a row to open the column drawer | `DsColumn` list. The profiling cell is a small bar whose red share is the null % ("Not profiled" before profiling) |

**Relations** (`relations-panel.tsx`)

| Component | Type | Purpose |
|---|---|---|
| Relations table: from/to column, type, editable role select, confidence (%, "—" for manual relations), source pill, validated checkbox | Sortable table | `TableRelation`s touching this table — `relationship_role` drafted by the **Relationship Interpreter** ([`DATASOURCE_DOC_AGENTS.md`](../DATASOURCE_DOC_AGENTS.md) §2). The project-wide view is the Relationships screen (§7) |
| "Add relation" button + Dialog | Cascading selects (from-column in this table, then to-table, then to-column, then relation type) | `POST /api/v1/relations/` |
| "Validate all relationships" button | Button, disabled when there is nothing to validate | `POST /tables/{id}/relations/validate-all/` |
| "Import relations (CSV)" button | Button + Dialog with file input | `POST /relations/import/`; per-row errors are shown |

### 5.3 Column detail — Drawer (opened from the Columns sub-tab)

| Component | Type | Purpose |
|---|---|---|
| Profiling stat tiles | Null count (+ %), distinct count (+ %), min, max | `profiling_stats` — percentages computed from stored counts, never stored ([`CATALOG_APP.md`](../CATALOG_APP.md) §3). Min/max show "—" when absent (e.g. at a restricted data-exposure level) |
| Distinct-value chips | Chip list, when `distinct_values` is present | The observed values of a low-cardinality column — the data `value_domain` is seeded from |
| Description | Textarea | `DsColumn.description` |
| AI suggestion panel | Read-only text + Accept / "Describe column" / "Describe column again" | `DsColumn.ai_description` — same accept flow as the table |
| "Save" / "Cancel" | Buttons | Persist the description |

### 5.4 SQL query configs — `/.../catalog/query-configs`

| Component | Type | Purpose |
|---|---|---|
| Datasource selector + table: name, purpose pill, active pill | Sortable table | `SqlQueryConfig` list per datasource |
| "New query config" button | Button + Dialog with SQL text | Create a reusable introspection/profiling/documentation query (`purpose`) |

---

## 5bis. Discovery — `/.../discovery`

What each source exposes against what the catalog holds, one data source at a time. Only object **names** are read from the source (the same listing as Schema Explorer's introspection picker) — no data — and nothing enters the catalog until the user introspects a selection.

Module: **`catalog`**. Both reads (`schema-preview`, `tables`) are `catalog: view` and cataloguing (`introspect`) is `catalog: run`; the screen extends Schema Explorer's picker rather than the connection settings of Data Sources, so it follows the catalog's permissions.

Wiring: `discovery/layout.tsx` guards `catalog`; `discovery/page.tsx` (server) computes `canRun` (`catalog: run`) and `canViewDatasources` (`datasources: view`) from `project.my_permissions` and renders `discovery/discovery-explorer.tsx`. No dedicated endpoint: hooks of `hooks/useCatalog.ts` — `useDatasources`, `useSchemaPreview` (`GET datasources/{id}/schema-preview/`, always re-read), `useTables` (`GET datasources/{id}/tables/`), `useTriggerIntrospect` (`POST datasources/{id}/introspect/`). The comparison is the pure `lib/discovery/diff.ts` (`diffSourceAndCatalog`, `introspectionRequest`), matched on `(schema_name, table_name)` like the picker.

| Component | Type | Purpose |
|---|---|---|
| Data source switch | Toggle chips (`role="group"`, single choice) | Which source to compare — one live listing at a time; defaults to the first |
| Summary tiles + "Re-read source" | Stat tiles + Button | New in source / Catalogued / Missing from source; re-reads the live listing |
| **New in source** | Checkbox grid + "Select all" + **"Introspect selected (n)"** | Objects the source exposes that are not catalogued. Selection and the button exist **only with `catalog: run`** (absent otherwise; the list stays readable) |
| Removal confirmation | Inline alert, "Remove and introspect" / "Cancel" | The introspect endpoint treats its list as the complete desired set. The request resends every catalogued object still in the source plus the selection; objects the source no longer exposes cannot be re-read, so they are left out and **removed** — when there are any, the user confirms first (same rule as the picker's delete-on-uncheck warning) |
| **Missing from source** | Linked list (warning tone) | Catalogued tables the source no longer exposes (renamed, dropped, out of reach) — link to Schema Explorer (`?openTable=`). Kept until the next introspection |
| **Already catalogued** | Linked list with row counts | Includes API child tables (`api_source.parent`), which the source listing never shows and which are never reported missing |
| API note | Text + link to Data Sources | An API source exposes its configured endpoints; proposing new endpoints from OpenAPI / `$metadata` is done in Data Sources (§4.2bis), shown with `datasources: view` |
| Status line | `role="status"` | After queuing: how many objects were queued and how many tables were removed; the catalog is re-read every 3 s for a minute while the background introspection runs |

Errors: a source that cannot be read shows the API message with "Try again"; no data source → a pointer to Data Sources.

---

## 5ter. Data Profiling — `/.../profiling`

Profiling coverage across every catalogued table of the project, and the actions that run it. The overview reads stored statistics only; profiling itself runs bounded read-only queries against the source, only on an explicit action.

Wiring: `profiling/layout.tsx` guards `catalog`; `profiling/page.tsx` (server) computes `canRun` (`catalog: run`) and renders `profiling/profiling-explorer.tsx`. Hooks in `hooks/useProfiling.ts`: `useProjectProfiling` (→ `lib/actions/profiling.ts` → `GET /api/v1/projects/{id}/profiling/?datasource=<id>`), `useProfileTable` / `useProfileDatasource` (reuse `triggerProfile` / `triggerProfileAll` of `lib/actions/catalog.ts` → `POST tables/{id}/profile/`, `POST datasources/{id}/profile-all/`, then invalidate profiling, catalog and quality queries). Column drill-down reuses `useTable` (`GET tables/{id}/`, which applies the data-exposure policy). Types in `types/profiling.ts`.

| Component | Type | Purpose |
|---|---|---|
| Datasource filter | Toggle chips, multi-select | `?datasource=` repeated; "All data sources" clears |
| Summary tiles | 4 stat tiles | Tables; Profiled X/Y with "% coverage"; Not profiled; Null-heavy columns (≥ the backend's threshold, 50 %; warning tone when > 0) |
| One section per datasource | Heading + "x/y tables profiled" + table | Columns: Table (expand toggle), Rows, Profiled, Columns (profiled/total once profiled), Null-heavy, actions |
| **"Profile all"** / **"Profile unprofiled"** per datasource | Buttons | `profile-all` with scope `all` / `unprofiled` (the latter only when something is unprofiled). **Only with `catalog: run`** |
| **"Profile"** / **"Re-profile"** per table | Button | `tables/{id}/profile/`. **Only with `catalog: run`** |
| "Open" per table | Link → `/catalog?openTable={id}` | The table in Schema Explorer |
| Column drill-down | Expandable row with a column table | Per column: type, PK, **Null %**, **Distinct %** (from `null_percentage` / `distinct_percentage`), Min, Max — min/max absent when the exposure policy kept values out |
| Status / error lines | `role="status"` / `role="alert"` | After queuing, coverage is re-read every 3 s for a minute (profiling runs in Celery, table by table) |

There is no "last profiled at" column: the catalog stores no profiling timestamp.

---

## 6. Quality & Integrity — `/.../quality`

A project-wide report of what stored profiling says is wrong or suspicious in the sources. **The findings come only from profiling already stored** — no query hits a source when the page loads; profiling itself is run from Schema Explorer or Data Profiling. Below the findings, a **Rules & integrity checks** panel holds user-declared quality rules and the referential-integrity (orphan) check of every relation; those **do query the source**, read-only and time-bounded (one COUNT per check through `run_read_only_query`, `catalog/quality_checks.py`), and only when someone clicks Run.

Wiring: `quality/layout.tsx` guards module `catalog` (`requireProjectModule`); `quality/page.tsx` (server) renders `quality/quality-explorer.tsx` (client), which reads through `useProjectQuality` (`hooks/useQuality.ts`) whose `queryFn` calls the `"use server"` action in `lib/actions/quality.ts` → `apiFetch` (BFF). Types in `types/quality.ts`. Backend: `GET /api/v1/projects/{id}/quality/?datasource=<id>` (repeatable; none = every datasource) → `{table_count, profiled_count, not_profiled[], empty_tables[], without_primary_key[], mostly_null[], constant_columns[], checks}` (`ProjectQualityView`, service `apps/catalog/quality.py`).

| Component | Type | Purpose |
|---|---|---|
| Datasource filter | Toggle chips (`role="group"`): "All data sources" + one chip per datasource, multi-select | Restricts the report to the chosen datasources (`?datasource=` repeated); "All data sources" clears the selection |
| Summary tiles | 7 stat tiles | **Tables**; **Profiled X/Y** with "N% coverage"; then one tile per finding category with its issue count (warning tone when > 0, except Not profiled) |
| One section per finding category | Heading with count + one-line explanation + table | **Not profiled** (no row count yet); **Empty tables** (profiled, zero rows); **No primary key** (a table with columns, none of them a declared PK); **Mostly null columns** (null share ≥ 50 % of the table's rows, with a "Null %" column, worst first); **Constant columns** (a single distinct value over a non-empty table) |
| Table name links | Link → `/catalog?openTable={table_id}` | Every finding opens the table in Schema Explorer |
| Empty states | Text + link to Schema Explorer | No table catalogued yet → introspect then profile; tables catalogued but none profiled → the tiles stay, the sections are replaced by "profiling must run first" |

The thresholds are pointers at what to look at, not verdicts. The same service backs the documentation block `data_quality`.

**Rules & integrity checks panel** (`quality/quality-checks.tsx`, shown once at least one table is catalogued, scoped by the same datasource filter). `quality/page.tsx` passes `canEdit` (`catalog: edit`) and `canRun` (`catalog: run`) from `project.my_permissions`. Hooks in `hooks/useQuality.ts`: `useQualityChecks` (→ `GET /api/v1/projects/{id}/quality-checks/?datasource=`), `useCreateQualityRule` / `useUpdateQualityRule` / `useDeleteQualityRule` (→ `POST projects/{id}/quality-rules/`, `PATCH|DELETE quality-rules/{id}/`), `useRunQualityRule` (→ `POST quality-rules/{id}/run/`, synchronous), `useRunDatasourceQualityChecks` (→ `POST datasources/{id}/quality-checks/run/`, queued); every mutation invalidates the checks and the findings (`checks` summary) queries.

| Component | Type | Purpose |
|---|---|---|
| Header actions | Buttons | **Run all checks · {datasource}** — one per datasource in the filter scope (hidden without `run`); queues every enabled rule + checkable orphan check, then the panel polls for 60 s. **New rule** (hidden without `edit`) |
| Rules section | Table | Rule type + one-line summary of its parameters + description; target (datasource, table link → `/catalog?openTable={id}`, column); severity pill; latest status pill (passed / failed / error / *Never run*) with check time; violations (row count for minimum-row rules, up to 5 sample values when the data-exposure policy allows, the error message on error); **Enabled** checkbox (disabled without `edit`); **Run** (`run`), **Edit** / **Delete** (`edit`, delete asks for confirmation) |
| Rule dialog | `Dialog` | Data source → table → column (column hidden for table-level types), rule type, type-specific fields (accepted values one per line; min/max — numeric text sent as numbers; pattern; minimum rows; custom SQL), severity, enabled, description. Regex is not offered for SQL Server sources (hint: use LIKE); API sources only offer custom SQL. When editing, data source / table / column / type are locked. Server refusals (`detail`) are shown in the dialog |
| Referential integrity section | Table | One row per relation: child column → parent column (table links), latest status + orphan count + sample orphan values, or **Not checkable** with the reason (cross-datasource relation) |

---

## 7. Relationships — `/.../relationships`

Every detected, declared or imported `TableRelation` of the project, across its datasources, in one reviewable list — the per-table Relations sub-tab (§5.2) is the same data seen from one table.

Wiring: `relationships/layout.tsx` guards module `catalog`; `relationships/page.tsx` (server) computes `canEdit` from `project.my_permissions` (`catalog: edit`) and passes it to `relationships/relationships-explorer.tsx` (client). Hooks in `hooks/useRelationships.ts`: `useProjectRelations` (list, via `lib/actions/relationships.ts`) and `useSetRelationValidated` (reuses the `updateRelation` action of `lib/actions/catalog.ts` → `PATCH /api/v1/relations/{id}/ {is_validated}`). Types in `types/relationships.ts` — `ProjectRelation` = `TableRelation` + `from_datasource_id`/`from_datasource_name`, `to_datasource_id`/`to_datasource_name`. Backend: `GET /api/v1/projects/{id}/relations/?datasource=<id>&validated=true|false&source=generated|manual|imported` (`ProjectRelationsView`; a datasource filter matches either side of the relation).

| Component | Type | Purpose |
|---|---|---|
| Filters | Selects | Datasource; review state (all / validated / to review); source (all / generated / manual / imported) |
| Relations table | Table with sortable column headers (§0.3) | **From → To** (datasource + table + column on each side), Type, Role, Confidence %, Source pill, Validated badge |
| Table name links | Link → `/catalog?openTable={table_id}` | Open either side's table in Schema Explorer |
| "Validate" / "Unvalidate" per row | Button | Toggles `is_validated`. **Only rendered with `catalog: edit`** — absent, not disabled, without it (`FRONTEND_ARCHITECTURE.md` §5) |

---

## 8. Data Lineage — `/.../lineage`

What depends on which source column or table: KPIs → the columns they're computed from; final SQL queries → the tables they read and, per output column, the source columns it comes from; the sources' own views, stored procedures and functions → the tables they read and write. Plain lists and tables.

Wiring: `lineage/layout.tsx` guards module `catalog`; `lineage/page.tsx` (server) renders `lineage/lineage-explorer.tsx` (client) reading through `useProjectLineage` (`hooks/useLineage.ts`) → `lib/actions/lineage.ts` → `apiFetch`. Types in `types/lineage.ts`. Backend: `GET /api/v1/projects/{id}/lineage/` (`ProjectLineageView`, `apps/projects/views.py`) → `{kpis: [{id, name, status, columns: [{column_id, column, table_id, table, datasource_id, datasource, role, aggregation}]}], queries: [{id, name, datasource_id, datasource, tables: [{id, table, reference}], unresolved: [], ambiguous: [], columns: [{output, transformation, sources: [{status, reference, table_id, table, column_id, column}]}], column_lineage: {status, error, warnings}}], routines: [{id, datasource_id, datasource, schema_name, name, signature, kind, table_id, reads: [{reference, status, table_id, table}], writes: […], calls: [], warnings: [], column_lineage: {status, error, warnings, columns} | null, fetched_at}], routine_scans: [{datasource_id, datasource, supported, status, error, routine_count, truncated, requested_at, finished_at}]}`. Rejected/archived KPIs and non-final/archived worksheets are excluded server-side; query SQL and routine definitions are parsed, never executed ([`SQL_DEV.md`](../SQL_DEV.md) §7, §18). `page.tsx` reads the project and passes `canScan = can(my_permissions, "sqldev", "run")`. The "Views & procedures" section is `lineage/routines-section.tsx`; its scan goes through `useScanRoutines` → `scanDatasourceRoutines` (`POST /datasources/{id}/routines/scan/`), the definition through `useSourceRoutine` → `getSourceRoutine` (`GET /routines/{id}/`). While a scan is `queued`/`running`, the lineage query re-polls every 3 s.

| Component | Type | Purpose |
|---|---|---|
| **"KPI → source columns"** section | One card per KPI | KPI name linking to `/kpis?openKpi={id}`, status pill, then a table: Data source / Table (link → `/catalog?openTable=`) / Column / Role / Aggregation (`KpiMetricLineage`). Empty state points at a KPI's detail in Business Rules & KPIs |
| **"SQL queries → source tables"** section | One table, one row per final worksheet (Query / Data source / Source tables read) | Query name (`"Query n"`) linking to `/sqldev?openQueryExec={id}`, its datasource, the catalogued tables it reads (each linking to Schema Explorer), and unresolved / ambiguous references as plain notes. **"Show column lineage (n)"** toggle (`aria-expanded`, "(unavailable)" when the parse failed) expands the column detail — output column ← source columns, same `ColumnLineageList` as SQL Intelligence's panel (§9.3). Empty state says to mark a worksheet final in SQL Intelligence |
| **"Views & procedures"** section — scan lines | One line per datasource that supports it | Datasource name and its last scan ("Never scanned.", "Scan queued…", "Scanning…", "N objects read on …" + a partial-list note when truncated, "Last scan failed: …" in error tone). **"Scan" / "Rescan" button only with `sqldev: run`**, disabled while a scan is pending. API sources are left out; a project with none that supports it says so |
| **"Views & procedures"** section — table | One row per routine (Object / Data source / Reads / Writes / Definition) | Kind pill (View / Procedure / Function), `schema.name` (functions and procedures with their `(signature)`; a view also catalogued as a table links to Schema Explorer), procedures called, warnings (dynamic SQL, missing definition) in warning tone, and for a view a "Show column lineage (n)" toggle; reads and writes as links to Schema Explorer for resolved tables, unresolved / ambiguous references as plain notes |
| Definition drawer | `Drawer` opened by "Definition" | The stored definition as read from the source, monospace, "shown as read, never executed"; an empty definition says it was encrypted or unreadable |

---

## 8bis. Knowledge Graph — `/.../graph`

The project as one graph: datasources, tables, relations, KPIs, final SQL queries and documentation insights. Assembled server-side from links the catalog already holds — nothing is queried at the source.

Wiring: `graph/layout.tsx` guards `catalog`; `graph/page.tsx` (server) renders `graph/graph-explorer.tsx` (client), reading through `useProjectGraph` (`hooks/useGraph.ts`, `placeholderData: keepPreviousData` so a filter change keeps the last graph on screen) → `lib/actions/graph.ts` → `GET /api/v1/projects/{id}/graph/?datasource=<id>&kinds=<k1,k2>` (`apps/projects/graph.py`, see `BACKEND_FUNCTIONALITIES.md`). Types in `types/graph.ts`. Rendered with **`@xyflow/react`** (also used by Agents Studio's canvas) and a custom node card; **no layout library**: `lib/graph/layout.ts` (`layoutGraph`) is a deterministic band layout — one vertical band per kind (datasources, tables, KPIs, queries, insights, left to right), tables grouped by datasource, datasources centred on their tables, KPIs/queries/insights ordered by the first table they link to, bands wrapping into extra columns past 18 rows. The same graph always lands in the same place; selecting a node never moves anything.

| Component | Type | Purpose |
|---|---|---|
| Legend + kind filter | Toggle chips with the kind's colour (`role="group"`) | Data sources, Tables, KPIs, SQL queries, Insights — switches kinds off server-side (`?kinds=`), never the last one |
| Datasource filter | Toggle chips, multi-select (shown with ≥ 2 datasources) | `?datasource=` repeated |
| Truncation notice | `role="status"` | The API caps the graph at 500 nodes (backbone first); the notice asks to narrow the filters |
| Canvas | `ReactFlow` + `Background` + `Controls` + `MiniMap` (coloured per kind) | Node cards coloured per kind (table: rows or "not profiled"; KPI: status; query: datasource; insight: kind). Edges: relation (solid when validated, dashed otherwise, labelled `from → to` column), KPI (amber), query (violet), insight (green, dotted), containment (grey). Read-only: no dragging, no connecting |
| Side panel | `aside` "Node details" | Facts per kind (rows, columns, documentation status; KPI status; unresolved/ambiguous SQL references; insight statement, kind, status, column, document), a deep link — tables `/catalog?openTable=`, datasources `/catalog?openDatasource=`, KPIs `/kpis?openKpi=`, queries `/sqldev?openQueryExec=` — and the list of connected nodes, each clickable to move the selection |
| Empty state | Text + link | Nothing catalogued yet → Schema Explorer |

---

## 9. SQL Intelligence — `/.../sqldev`

> Queries are drafted, refined and previewed in the **source datasource's own dialect**, directly against that `DataSource`. SQL Intelligence targets no platform: there is no conversion to another dialect and nothing is deployed anywhere. A final query is also a lineage artefact — the catalogued tables it reads are derived from its SQL (§9.3, §8). Full spec: [`SQL_DEV.md`](../SQL_DEV.md).

### 9.1 SQL Intelligence workspace — `/.../sqldev`

The left rail is a two-mode switch: a "Queries" / "Chat" toggle swaps between the worksheet tree and the active worksheet's chat panel. The right rail is the context rail (§9.3), shown whenever a worksheet tab is open.

| Component | Type | Purpose |
|---|---|---|
| Workspace mode switch: "Normal" / "SQL Studio", top-right | Toggle button, not persisted (every page load starts in Normal) | Swaps the whole layout between the chat-driven view described below and the SSMS-inspired SQL Studio view, which goes full-viewport — see §9.4. Worksheet tabs are shared between both modes. Disabled (with a hover title saying why) while no worksheet is open; closing the last tab from inside Studio returns to Normal |
| Left-rail mode switch: "Queries" / "Chat" | Segmented toggle | Swaps the left column's content; does not change which worksheet tab is active. Normal mode only — Studio replaces this column with its object tree (§9.4) |
| — "Queries" mode: Active / Archived / "+ New" segmented control | Segmented buttons | Switches the tree between the grouped view and a flat "Archived" list ([`SQL_DEV.md`](../SQL_DEV.md) §14). "+ New" is an action, not a view: it opens the New query dialog and never takes the selected styling; from the Archived view, creating switches back to Active (`SQL_DEV.md` §17.3) |
| — "Queries" mode: search box | Text input (small) | Filters both views as you type, on the worksheet's "Query n - datasource" name — so a datasource's name keeps its whole group and a query's own name narrows within it. Groups force-expand while a search is active; an empty result says so. Client-side over the loaded list (`SQL_DEV.md` §17.3) |
| — "Queries" mode, Active view: worksheets **grouped by datasource**; row-level "Archive" action on hover | Tree | `GET .../query-execs/` (`?archived` unset/`false`). Groups are keyed by datasource *id* (two datasources may share a name). Groups collapse/expand (chevron + count in the header, state remembered per project); opening a query collapses every other group; rows read **"Query n"** — `Query {table_seq}`, the same name the backend uses, the worksheet's position within its datasource — sorted by n; the active worksheet's row is highlighted. Archiving from the tree also closes the worksheet's tab (`SQL_DEV.md` §17) |
| — "Queries" mode, Archived view: flat list ("Query n - datasource", archived-at date, "Unarchive" action) | List | `GET .../query-execs/?archived=true` (`SQL_DEV.md` §14) |
| — "Chat" mode: prompt input panel (until the first generation), then chat history + input | Textarea + "Generate SQL" button, then a conversational chat panel (message history + input box) | Natural-language prompt → LLM (`QueryExec.prompt`), then iterative refinement of `source_sql` (`QueryExecMessage` history) for the active worksheet — the one agent with real chat memory, since writing correct SQL is inherently back-and-forth (`SQL_DEV.md` §2–§3) |
| Tab bar (one tab per `QueryExec` worksheet) | Tabs | Each tab is named **"Query n - datasource"** (`queryExecNameWithDatasource`), with the prompt as the hover title — a tab sits outside the tree's groups, so it carries the datasource name that gives the number meaning. Open tabs and the active one survive a refresh (remembered per project in `localStorage`, re-opened only for worksheets that still exist); switching projects clears them (`SQL_DEV.md` §16–§17) |
| New query dialog (datasource picker — required, pre-selected when the project has a single datasource; prompt textarea, pre-filled with "Develop the Query" and editable) | Dialog | Creates a `QueryExec` (`datasource` fixes the dialect for the worksheet), opens it as a tab, switches the left rail to Chat and fires "Generate SQL" automatically (`QueryExecChatPane`'s `autoGenerate` prop) |
| "Context" toggle + right rail | Toggle + Panel | See §9.3. Available in SQL Studio mode too — Studio is where SQL gets written by hand, which is exactly when you want to see what the agent was shown |

### 9.2 Query exec worksheet (tab)

There is no header row above the editor: the tab bar names the worksheet, the "Source SQL ({dialect})" label carries the dialect, and the tree row carries the status (`SQL_DEV.md` §17.4).

| Component | Type | Purpose |
|---|---|---|
| "Source SQL ({dialect})" editor | Plain monospace `<textarea>` in Normal mode; CodeMirror in SQL Studio (§9.4) | `source_sql`. Manual edits are a first-class path (`SQL_DEV.md` §6) |
| "Preview" button | Button | Executes `source_sql` synchronously against `datasource` — read-only enforced, hard-capped at 1000 rows, statement timeout (`SQL_DEV.md` §4) |
| `ResultGrid` | Plain scrollable `<table>`, 10 rows by default with "Show more"; "truncated at 1000 rows" badge when applicable | `preview_sample` — "Show more" reveals the rest of the already-fetched sample, up to the 1000-row server cap |
| Execution log panel | Inline error block (monospace, shown only when the last preview failed) | `execution_log` — the database's own error |
| "Mark as final" button (labelled "Save" in Studio) | Button (secondary), enabled only when `can_finalize` and the editor has no unsaved edits | Sets `status = final` — gated server-side on a successful preview of the *current* SQL; editing `source_sql` afterwards reverts to `generated` (`SQL_DEV.md` §5). Only `final`, non-archived worksheets count on the Overview, in Data Lineage and in the documentation's `sql_queries` block |

Unresolved table references in AI-generated SQL are recorded as `warnings` on the assistant's chat message (`SQL_DEV.md` §3); the SQL is still shown, editable and previewable.

**API datasources.** A worksheet on a REST/OData datasource is written in DuckDB (the editor's dialect label says so, from `dialect_name`). `ResultGrid` — shared with SQL Studio's quick preview — shows a banner above the result when the preview read only part of an API's records ("Computed on a sample of the API's records, not all of them — api.orders: 10,000 records…") or when some values didn't fit their column's type and show as null ([`API_DATASOURCES.md`](../API_DATASOURCES.md)). No banner for a database, nor for an API read in full.

### 9.3 Context rail (right rail)

Shown for the active worksheet tab. `ContextRail` (`context-rail.tsx`): two stacked collapsible sections that answer *what will the next prompt contain?* — Relevant tables and Related knowledge — plus, below them, **Source tables read**, which answers *what does the SQL actually touch?*

| Component | Type | Purpose |
|---|---|---|
| "Context" toggle, top-right next to the SQL Studio switch | Toggle button (`aria-pressed`), persisted to `localStorage` | Shows/hides the whole rail. **One flag across both modes**, so the toggle doesn't silently revert on switching. Disabled with no worksheet open |
| Section headers ("RELEVANT TABLES" / "RELATED KNOWLEDGE" / "SOURCE TABLES READ") | Chevron buttons (`aria-expanded`), each persisted | Collapse any section to its header. All can be collapsed at once — the headers stay, so it's always reversible |
| Divider between the first two | Drag handle (`role="separator"`, horizontal) | Trades height between Relevant tables and Related knowledge; the ratio (default **0.5**) is persisted and clamped to 0.2–0.8. **Absent while either half is collapsed**. Source tables read sits outside the split and caps its own height |

**Relevant tables.** Reads/writes `QueryExec.relevant_tables`, the curated per-worksheet subset of the datasource's tables the chat agent's catalog summary is built from (`SQL_DEV.md` §3.1).

| Component | Type | Purpose |
|---|---|---|
| Selected-table count ("N tables in context") | Text | Size of the working set shown to the AI |
| ⓘ explainer toggle | Icon button, persisted | Shows/hides the "Only these tables (and their documented columns)…" paragraph |
| "Suggest with AI" button | Button (secondary) | Re-runs the table-relevance filter (`POST .../suggest-tables/`), overwriting the current selection with a fresh suggestion from `QueryExec.prompt` — distinct from the implicit seeding on a worksheet's first generation |
| Selected tables list: schema.table, readiness `StatusPill`, remove (×) | List, draggable and double-clickable | Each row is a real `DsTable` under the worksheet's `datasource`; removing one calls `PATCH` without it. Double-click or drag a row into the SQL editor to insert its qualified name (below) |
| Empty state ("No tables selected yet...") | Text | Shown when `relevant_tables` is empty and no suggestion has run yet |
| "+ Add table" → search input + filtered list of not-yet-selected tables | Button → Input + list | Manual add — filtered by schema/table name; clicking a row adds it via `PATCH` |

**Related knowledge.** The client-documentation insights the next prompt will carry, from `GET /api/v1/query-execs/{id}/related-knowledge/` (`QueryExecDetailViewSet.related_knowledge`). It returns exactly what `agent.documented_rules` injects — the same call, not a second selection with its own rules, so the rail never claims rules are applied that aren't. `view` verb, not `run`: it reads documentation and calls no provider. Each row shows the statement plus its kind (`business_rule`, `join_rule`, `grain`…) and expands to its provenance — source document, page ref, target table/column, and the verbatim `evidence` quote. A `draft` insight is flagged as unreviewed (when that datasource has `use_unreviewed_insights` on). Scoped by `relevant_tables`, so it follows the section above — which is why the query key includes the table ids.

**Source tables read** (`source-tables-read-panel.tsx`). The catalogued tables the worksheet's **saved** SQL reads, from `GET /api/v1/query-execs/{id}/lineage/` — parsed by the backend, never executed (`SQL_DEV.md` §7). Unlike Relevant tables (what the agent is *shown*), this is what the query *touches*, so it follows `source_sql`: save new SQL and the list is re-parsed. Each table links to Schema Explorer via `?openTable=`; references the parser could not pin to exactly one catalogued table are listed as plain notes ("Not in the catalog: …", "Matches several catalogued tables: …"). "No SQL yet." on an empty worksheet, "This SQL reads no catalogued table." when nothing resolved. The same parse feeds Data Lineage (§8) for final worksheets. **Columns:** below the tables, the same response's `columns` / `column_lineage` (`SQL_DEV.md` §7.1) rendered by the shared `components/column-lineage-list.tsx` — one line per output column, `output ← schema.table.column, …` (each resolved source linking to Schema Explorer), a "derived" tag when an expression computes it, "computed, no source column" for constants/`COUNT(*)`, unresolved/ambiguous sources as written with "(not in the catalog)" / "(matches several catalogued columns)", warnings (an unexpanded `*`) in warning tone. A parse failure shows "Column lineage unavailable: …" and leaves the table list as is.

**Inserting a table into the query.** Rows carry the qualified name as `text/plain` on drag, which CodeMirror's own drop handler reads — so Studio needs no extra wiring. Normal mode's Source SQL box handles `onDrop` explicitly: that textarea is controlled, so a native drop's DOM write would race React's next render. The browser moves the caret to follow the pointer during a drag, so `selectionStart` is already the drop point when the handler fires. Both paths and the double-click go through one `SqlInsertHandle` (`query-exec-worksheet.tsx`) that routes to whichever editor is mounted, so the rail never has to know which mode is active.

### 9.4 SQL Studio mode

An SSMS-inspired alternate view of the same worksheet tabs, toggled workspace-wide (§9.1). Edits whatever `QueryExec` is already open — **no query-creation flow of its own**: "+ New" exists only in Normal mode. Full spec: `SQL_DEV.md` §15.

| Component | Type | Purpose |
|---|---|---|
| The mode itself | Full-viewport surface | Studio takes the whole window — the page padding is escaped and the project sidebar (§1.3) is **unmounted**, not merely covered, so nothing behind it is tab-focusable. Exit via the top-right "✕ SQL Studio" button; leaving the page while in Studio restores the sidebar |
| Object tree, replaces the left rail | Tree (schema → table → column) | Scoped to the active worksheet's datasource. Columns lazy-load on expand. Double-click a table/column to insert its name at the cursor |
| Right-click a table → "Select top 100 rows" | Context menu → modal | Runs a dialect-correct throwaway `SELECT TOP 100`/`LIMIT 100` against that table — a dedicated endpoint, not a `QueryExec` preview (`SQL_DEV.md` §15). Closed via ×, Escape, or a backdrop click |
| Splitter between the SQL editor and the results | Drag handle (`role="separator"`, horizontal) | Trades height between SQL and results, remembered in `localStorage` (`sqldev-studio-editor-height`), clamped so neither pane can be squeezed away |
| `StudioSqlEditor` | CodeMirror 6, dialect-matched syntax highlighting | Colours follow the worksheet's `dialect_code`; the theme is built from the app's CSS variables, so it tracks light/dark |
| "Format SQL" button | Button (secondary) | `sql-formatter`, dialect-aware, applied to local editor state (still needs saving) |
| "Run ▶" button, `Ctrl`/`Cmd`+`Enter` | Button (primary) + shortcut | The same preview action as Normal mode's "Preview" |
| Context rail | — | Behind the same "Context" toggle as Normal mode (§9.3) |

---

## 10. Business Rules & KPIs — `/.../kpis`

Detail of the pipeline: [`KPI_PROCESSING.md`](../KPI_PROCESSING.md).

### 10.1 KPI documents — `/.../kpis/documents`

| Component | Type | Purpose |
|---|---|---|
| File input (styled) | Upload | `DocResource` upload (Word/PDF/Excel) |
| Documents table: title, file type, extraction `StatusPill`, uploaded by/at, row actions | Table (polls every 2.5 s while any row is `pending`) | `DocResource` list |
| Extraction `StatusPill` | Badge | pending / done / failed — failed shows the `extraction_error` reason inline, plus a "Retry extraction" action |
| "View extracted text" row action | Text button + Drawer (read-only text panel) | `extracted_text` review |
| "Extract KPIs with AI" button (once extraction is `done`) | Button | **KPI Extractor** — structured KPI extraction from the document text, landing as `draft` for review ([`DATASOURCE_DOC_AGENTS.md`](../DATASOURCE_DOC_AGENTS.md) §3) |

### 10.2 KPI list — `/.../kpis`

| Component | Type | Purpose |
|---|---|---|
| Active/Archived view toggle | Segmented buttons | Switches between the domain-tab view below and a flat "Archived" list (`KPI_PROCESSING.md` §13) |
| Coverage line ("N of M KPIs validated.") | Text | Maturity signal (`KPI_PROCESSING.md` §9) — Active view only |
| Domain tabs (Finance, Sales…), each labelled with a count | Drag-reorderable tabs (`SortableTabs`) | Filter by `KpiDomain` — Active view only. Tab order is a personal, per-(user, project) preference persisted via `ProjectUiOrder` (`KPI_PROCESSING.md` §12) |
| Table per domain tab: drag handle, name (+ "possible duplicate" pill), formula, granularity, status pill, lineage indicator ("✓ N linked" / "⚠ not linked"), row-level "Archive" action | Table with drag-reorderable rows (`SortableRows`/`SortableRow`) and sortable column headers; click a row to open the detail | `ProjectKpi` list (`?archived` unset/`false`). Row order within a domain is likewise a personal preference (`KPI_PROCESSING.md` §12) — a column sort overrides it as a view and suspends drag until cleared, never rewriting it (§0.3). Lineage sorts by `lineage_count`, so ascending puts the unlinked KPIs first |
| Status `StatusPill` | Badge | draft / validated / rejected |
| "New KPI" button, "Documents" link | Button (primary) + Dialog form | Manual `ProjectKpi` creation — hidden in the Archived view |
| Archived view: flat table (name, domain, status as of archiving, archived-at, "Unarchive" action) | Sortable table, no row detail | `ProjectKpi` list (`?archived=true`); the "Archived" column sorts by the raw timestamp |
| Deep link `?openKpi={id}` | Query param read on mount | Opens that KPI's detail drawer — used by AI Logs scope links (§3.4), Data Lineage (§8) and the Knowledge Graph (§8bis) |

### 10.3 KPI detail — Drawer (`kpi-detail-drawer.tsx`)

| Component | Type | Purpose |
|---|---|---|
| Duplicate-resolution banner (only when `duplicate_of` is set) | "Possible duplicate of …" + Accept as new / Merge / Discard | `POST /kpis/{id}/resolve-duplicate/` (`KPI_PROCESSING.md` §5) |
| Source excerpt (only when `source_excerpt` is set) | "Sourced from {document}" + quote | One-glance verification against the original document |
| Name / description / formula / granularity fields | Form | `ProjectKpi` fields |
| Domain select | Select | `KpiDomain` |
| "Computed from" preview (once lineage exists) | Read-only text, derived client-side from lineage rows | `KPI_PROCESSING.md` §7 |
| Lineage section: linked columns (`table.column` · role · aggregation) | List + remove action | `KpiMetricLineage` — the project-wide view is Data Lineage (§8) |
| "Suggest with AI" button | Button + suggestion list with per-suggestion add | **Lineage Mapper** — suggestions from the KPI's formula/description against documented columns of `ready` tables ([`DATASOURCE_DOC_AGENTS.md`](../DATASOURCE_DOC_AGENTS.md) §4); an explicit "insufficient documented data" reason when there is none |
| Manual column picker | Cascading datasource → table → column selects + role + aggregation | Add a `KpiMetricLineage` row by hand |
| Status control | Segmented buttons | draft / validated / rejected — validated disabled with a tooltip until ≥ 1 lineage row exists (also enforced server-side) |
| Audit footer | Text | created_at, updated_at |
| "Archive KPI" button | Button (destructive-styled) | Same archive action as the list row's; closes the drawer on success (`KPI_PROCESSING.md` §13) |

---

## 11. Documentation — `/.../documentation` (cross-cutting deliverable)

Composes the project's catalog, knowledge, KPIs and SQL into a presentable, exportable document. Last item of the **Analyze** group. Full spec: [`DOCUMENTATION_MANAGEMENT.md`](../DOCUMENTATION_MANAGEMENT.md). Data flows through server actions → `apiFetch` (BFF); no `app/api` routes.

### 11.1 Document list — `/.../documentation`

Card grid of documents (title, status pill, audience, template, section count, version / last-built). Actions per card: **Open** (→ editor), **Duplicate**, **Archive** (soft-delete, reversible in the database) and **Delete** — a permanent removal that takes the document's sections, built snapshots and every exported file with it. Delete is the one action on this screen that asks first: a confirmation dialog naming the document and its version count, pointing at Archive as the reversible option.

"New document" opens a dialog: title, subtitle, built-in **template** and **theme** pickers, and a **Language** picker (Français / English, default Français) → creates the document with its sections pre-seeded from the template. The language drives every label the *product* writes into the rendered document (section default titles, table headers, stat-tile captions, empty states); the *user's* own content — table/KPI descriptions, rich text, the title — stays in the language it was authored in, which the picker's help text says. Empty state points at the built-in templates.

### 11.2 Editor — `/.../documentation/[documentId]`

Three panes:

- **Outline** — the sections, `@dnd-kit` drag-reorder (shared `SortableRows`), per-section include checkbox; "+ Add" opens a block palette grouped by domain (`lib/documentation/blocks.ts`: Structure, Project & sources, Catalog, KPIs, SQL & agents, Cross-cutting). Blocks flagged `implemented: false` in that file are tagged "soon". **Clicking a row scrolls the preview to that section** and opens it in the Inspector; the row carries a nonce alongside the anchor so clicking the *same* row again re-scrolls. An **excluded** section is selected but not scrolled to — it isn't rendered, so there's no anchor; the struck-through row already says so.
- **Preview** — an iframe rendering the live document HTML (`?live=1`), re-fetched on every edit. Served from a `blob:` URL rather than `srcDoc`: with `srcDoc` the framed document has no URL of its own, so a table-of-contents link (`#section-12`) would resolve against the *parent* page and navigate the iframe to the editor route. A blob document is also **same-origin** with the page that created it, so the editor can reach `contentDocument` and `scrollIntoView` the `section-<id>` anchor the builder emits (`builder.py`). The scroll is applied on both the click *and* the iframe's `load`, because either can come first — a regenerated preview is a fresh document.
- **Inspector** — the selected section: title, include toggle, a Markdown body editor for `rich_text`, a scope picker (data sources / KPI domains) for scoped blocks, a table cap for `catalog_table_detail`, and delete.

The header carries a **Language** select (switchable after creation: it PATCHes the document and the live preview re-renders; the next Build freezes that wording into the snapshot, so an already-built snapshot keeps its language), a **Build** button (freezes a versioned snapshot), a **Coverage %** badge, and an **Export ▾** menu (`export-panel.tsx`) offering **PDF** and **Word** (`html` is served by the API but not offered). Picking one queues the render (Celery, status polled) and **the download starts on its own** when it's ready, via a client-side Blob (binary rides the BFF as base64 — the browser never holds the JWT). A failed render shows its error. Earlier exports stay on the server; re-exporting is one click.

Every block type in the palette has a backend collector (`apps/documentation/collectors/`), including the catalog ERD diagram (inline SVG generated server-side, so the preview and the PDF show the same picture; the Word export carries the same graph as a table), data quality (the same service as Quality & Integrity, §6), KPI lineage, SQL queries (final worksheets per datasource) and the raw appendix. A section whose block type is no longer offered renders as a placeholder rather than failing the build.

---

## 12. Agents Studio & Agents Workspace — `/.../agents-studio`, `/.../agents-workspace`

> The **AI Insights** group of the sidebar (§1.3), marked experimental. This section sketches the screens' shape; the node types, config fields and features are specified in [`AGENT_BUILDER.md`](../AGENT_BUILDER.md), the run engine in [`AGENTS_ENGINE.md`](../AGENTS_ENGINE.md) and autonomous agents in [`AUTONOMOUS_AGENT.md`](../AUTONOMOUS_AGENT.md).

### 12.1 Agents Studio — the drag-and-drop workflow *builder*

| Component | Type | Purpose |
|---|---|---|
| Workflow list (`/.../agents-studio`) | Table + New / Edit / Duplicate / Delete + "Plan an agent" + "Charters" | `WorkflowDefinition` CRUD. The Edit dialog holds the name, a Status control (Draft / Active / Archived) and a "Use as a template" toggle; the New workflow dialog offers "Start from template" — a picker of the project's own and platform templates that deep-clones the chosen one into a fresh draft. **"Plan an agent"** opens a dialog (objective + data source) in which the planner drafts a proposed workflow and navigates to it; the draft carries a "Generated draft — planned from your objective" banner. **"Charters"** opens the `AgentCharter` manager — the authority contract for an autonomous agent: objective, a whitelist of tools (from the ToolSpec registry), write authority capped at Draft, data scope, hard budgets and escalation; every edit is versioned. Each charter row has **Run** (launches an autonomous reasoning-loop run), **Runs** (its runs with live status, the final answer/coverage synthesis, estimated LLM spend — calls · tokens · ~$ — and a **Cancel** button on a paused run; clicking a run shows its **live trace**: reasoning steps, each tool's status and the run's estimated spend, polled while it runs) and **Eval** (the charter's **eval suite**: each case is an objective — blank replays the charter's own — plus an assertion on the run's final answer, with an inline add form, per-case Run, **Run all**, and an `x/y passing` rate over the cases that reached a verdict; each row shows its verdict, assertion, last answer, critic verdict and cost). A case runs the charter *for real* — same tools, budgets and critic — so a suite is refused (429) when the charter's period budget is exhausted. An **Escalations inbox** at the top lists paused runs awaiting a human, with a guidance box + Resume / Cancel |
| Canvas (`/.../agents-studio/[workflowId]`) | `@xyflow/react` node-and-edge canvas, collapsible palette, node inspector, MiniMap, fullscreen toggle | Build/edit one workflow's node graph (executed by the LangGraph engine, `agents_runtime`). The ACTIONS palette includes `http_tool` — URL, method, headers (JSON object), body, JSON response-path and timeout; its response body is referenceable in a downstream Get Answer's Prompt Builder (an "HTTP Tool" optgroup). `filter_relevant_items` / `chunk_input` pick a connected upstream node as the source, then configure a keyword filter (keywords, any/all, case) or chunking (size, overlap); their output is referenceable downstream (a "Filter / Chunk" optgroup). A **Versions** panel saves immutable graph snapshots on demand (optional label), lists them, shows a client-side diff of a version against the current graph (nodes/edges added/removed/modified, matched by type + label), and restores one non-destructively (the current graph is snapshotted first). A **Secrets** panel manages project-scoped secrets an HTTP Tool references as `{{secrets.NAME}}` — write-only (only the name is shown after saving) |

### 12.2 Agents Workspace — the chat screen that *uses* an agent

| Component | Type | Purpose |
|---|---|---|
| Picker + recent chats (`/.../agents-workspace`) | Agent dropdown (active workflows with a Prompt trigger of type "Explore Data Source") + Data Source dropdown + "Start chat", recent-sessions table | Create/resume an `AgentChatSession` |
| Chat screen (`/.../agents-workspace/[sessionId]`) | Message thread (animated "thinking" indicator), file-attachment picker, send box | Sending a message (`agents_workspace: run`) runs the agent's workflow in Celery with live events over WebSocket. When the workflow has a single final Get Answer node, the assistant reply is that node's result (shown as "thinking" until it lands); otherwise the reply says the agent has no single final Get Answer step. Human interruption (`ask_user`) pauses the run until the user answers |
| Execution view (`/.../agents-workspace/[sessionId]/execution/[messageId]`) | Read-only `@xyflow/react` canvas (reuses the builder's node rendering) + inspector panel | Reached by right-clicking a user message → "See Workflow"; clicking the Prompt node, a Get Answer node, or an attached Variable / Catalog Data node shows its data for that message |
| Catalog data JSON viewer (`/catalog-data`, outside the app shell) | Bare JSON view | Opened from a Catalog Data node's "See all data" link — the raw catalog DS/Tables/Columns/Relations groups configured on that node |
| Get Answer result viewer (`/get-answer-result`, outside the app shell) | Bare prompt + answer (or error) | Opened from a Get Answer node's "See full prompt and answer" link — reads the result computed when the message was sent; never triggers a new LLM call |

---

## 13. Origin systems — `/origin-systems` (super users only)

Platform-level catalogue references, outside any organization — hence a route at app level rather than under `/orgs/...`. The entry point is an **"Origin systems"** link in `AppHeader`, rendered only when `useCurrentUser().data?.is_superuser` is true; the screen also refuses to render its controls for anyone else rather than showing buttons that would 403. The API enforces both regardless.

| Component | Type | Purpose |
|---|---|---|
| Reference list | Rows with logo, name, counts | Each row: logo (or the name's initials), table count, version, capture date and source datasource, and **how many datasources across the platform use it**. A retired reference (`is_active = false`) is tagged and stays visible here while disappearing from the assignment picker everywhere else |
| "New origin system" / "Configure" | Button → Drawer | Name, description, logo upload, and the datasource to capture from |
| "Capture the documentation from" | Select of the capturable datasources | Labelled `datasource — organization / project (n tables, m documented)`, most-documented first. **Only datasources that carry documentation appear** — an undocumented catalogue would capture into an empty reference. The one legitimate cross-organization read, super-user-only, exposing names only (no host, no credential). Creating and capturing happen in one submit |
| Logo | File input → served via the BFF | The image is fetched from `/api/origin-systems/{id}/logo`, a Next route handler proxying the backend with the session cookie. Backend media is **not** browser-reachable (Traefik sends everything but `/ws` to Next, and DRF's media URLs point at the internal backend host), so the API exposes a `has_logo` flag rather than a URL |
| "Re-capture (vN → vN+1)" | Button (secondary) | Replaces the reference's content from the selected datasource and bumps the version. **Never touches the datasources already assigned** — each owner re-imports when they choose, which the drawer says |
| "Available for assignment" | Checkbox | Retires a reference without deleting it |
| "Delete" | Button (destructive) | Removes the reference; assigned datasources keep the documentation they imported |

---

## Summary — screens per domain

| Domain | Screens |
|---|---|
| Cross-cutting | Login, Register, App shell, 404 |
| Organizations | Org list, Create org, Org settings (General / Members / Roles / Access review) |
| Projects | Project list, New project wizard (Details → Review & create), Overview (stat tiles + breakdown charts), Project settings (General / Members / AI / Roles / AI Logs) |
| Data Sources | Datasource list, Add/edit drawer (3 revealed steps), API Endpoints panel |
| Discovery | Source vs catalog per datasource (new / missing / catalogued), introspect a selection |
| Schema Explorer | Explorer (tree + datasource dashboard tab), Table detail tab, Column drawer, SQL query configs |
| Data Profiling | Project profiling coverage (per datasource and table), profile actions, column drill-down |
| Quality & Integrity | Project quality report (summary tiles + one section per finding category), rules & integrity checks |
| Relationships | Project relationships list (filters, validate/unvalidate) |
| Data Lineage | KPI → source columns, SQL queries → source tables/columns, views & procedures |
| Knowledge Graph | Graph canvas (legend/kind and datasource filters, minimap), node detail panel with deep links |
| SQL Intelligence | Workspace (tree grouped by datasource, chat, context rail), Query exec worksheet, SQL Studio mode |
| Business Rules & KPIs | KPI documents, KPI list, KPI detail drawer |
| Documentation | Document list, 3-pane editor (outline / live preview / inspector) |
| Agents Studio | Workflow list (charters, runs, evals, escalations), Canvas editor |
| Agents Workspace | Picker + recent chats, Chat screen, Execution view |
| Origin systems *(super users)* | Reference list, Configure drawer |

---

## Not yet implemented

- **Account settings** (`/account`): avatar, name/phone/job title, preferences (`Profile.preferences`), change password.
- **Login/register extras**: "Forgot password?" flow, password strength meter, terms acceptance.
- **Error boundaries** beyond 404: dedicated 403 and 500 screens.
- **Global shell affordances**: command palette (`⌘K`), notification bell / async task center (long-running work — introspection, profiling, AI documentation, document analysis, exports — reports progress through per-screen polling), user avatar menu, org/project switcher dropdown, a global AI-assist toggle.
- **Datasource detail page** (`/.../datasources/[dataSourceId]`): overview card, tables link-through, introspection history. API endpoints are managed in a drawer from the list instead (§4.2bis).
- **Schema Explorer**: an ER diagram mini-view in the table tab (the ERD exists as a documentation block, §11), a `value_domain` editor and an "is documented" toggle in the column drawer.
- **SQL Intelligence**: autocomplete in the CodeMirror editor, syntax highlighting in Normal mode, virtualized result grid.
- **Business Rules & KPIs**: drag-and-drop upload zone, bulk select / bulk validate, a project-wide column search for manual lineage.
- **Overview**: a date-range filter on the stat tiles and breakdowns (all-time totals today).
