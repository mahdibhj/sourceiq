# SourceIQ — Frontend Architecture

> Complements [`ARCHITECTURE.md`](../ARCHITECTURE.md) and [`BACKEND_ARCHITECTURE.md`](../backend/BACKEND_ARCHITECTURE.md)
> with the technical conventions of the Next.js application. Screens are described in
> [`FRONTEND_SCREENS.md`](./FRONTEND_SCREENS.md).

---

## 1. Tech stack

| Component | Choice |
|---|---|
| Framework | Next.js 15 (App Router), TypeScript |
| Styling | Tailwind CSS v4 |
| UI components | Small set of in-house primitives in `components/ui/` (no external component library) |
| Data fetching / server cache | TanStack Query (React Query) |
| Light client state | Zustand (UI state shared across components) |
| Forms | React Hook Form + Zod (validation) |
| Graph canvases | `@xyflow/react` (Agents Studio, Knowledge Graph) |
| SQL editor | CodeMirror (`@uiw/react-codemirror`, `@codemirror/lang-sql`) |
| Drag and drop | `@dnd-kit/core` + `sortable` + `utilities` |
| API access | Typed `apiFetch<T>` wrapper (`lib/api/client.ts`) + hand-written domain types (`types/`) |
| Authentication | JWT handled by the Next.js server (BFF pattern), `httpOnly` cookies |
| Tests | Vitest + React Testing Library (unit/components), Playwright (e2e) |
| Containers | Docker, multi-stage build (Node 20) with `output: 'standalone'` |

---

## 2. Authentication — BFF (Backend-For-Frontend) pattern

The browser never sees the raw JWT. Next.js acts as a proxy:

```
Browser
  → POST /api/auth/login (Next.js Route Handler)
      → POST {BACKEND_INTERNAL_URL}/api/v1/auth/login/  (Django, server side)
      ← {access, refresh}
      → Next.js sets httpOnly, sameSite=lax cookies (secure when COOKIE_SECURE=true): "access_token", "refresh_token"
  ← the browser never receives the tokens in clear

Browser → any application request (Server Component / Server Action / Route Handler)
  → reads the httpOnly cookie server-side
  → attaches "Authorization: Bearer <access>" to the Django call
  → on 401: refreshes via /api/v1/auth/refresh/ and replays the request, otherwise the user is sent to /login
```

- `middleware.ts` protects every application route (everything except `/login` and `/register`, static assets
  and `/api`): a valid access cookie passes; an expired one is refreshed in the middleware using the refresh
  cookie; otherwise the user is redirected to `/login?next=<path>`.
- Token handling is centralised in `lib/auth/`: `tokens.ts` (cookie names and options, lifetimes mirroring
  `SIMPLE_JWT`, refresh call — usable from both Edge middleware and Node) and `session.ts` (read/write of the
  current request's cookies). No other file manipulates tokens directly.
- Route Handlers under `app/api/auth/` (`login`, `register`, `refresh`, `logout`) relay to the backend and set or
  clear the cookies.
- The browser never calls Django directly: `BACKEND_INTERNAL_URL` is server-only (no `NEXT_PUBLIC_` prefix).
  Resources the browser loads by URL from the backend (an origin system's logo, the access-review CSV download)
  are served by dedicated Route Handlers (`app/api/origin-systems/[id]/logo/route.ts`,
  `app/api/organizations/[orgSlug]/access-review/export/route.ts`) that read the cookie server-side, validate
  their path parameter, and forward the call with the user's JWT — the backend still enforces the permission.
- **Real-time**: the WebSocket for agent runs (`hooks/useSessionSocket.ts`, `hooks/useTestRunSocket.ts`) connects
  to `/ws/...` on the page's own origin. Behind the Traefik proxy, pages and `/ws/*` share one origin, so the
  browser sends the httpOnly `access_token` cookie on the handshake — no token is exposed to JavaScript.

---

## 3. Project layout

```
frontend/
├── next.config.ts                # output: 'standalone'
├── middleware.ts                 # route protection + transparent refresh
├── app/
│   ├── (auth)/
│   │   ├── login/
│   │   └── register/
│   ├── (app)/                    # protected routes
│   │   ├── layout.tsx
│   │   ├── origin-systems/       # origin systems administration (superuser)
│   │   └── orgs/
│   │       ├── page.tsx          # organization list
│   │       └── [orgSlug]/
│   │           ├── settings/     # organization settings (members, roles, access review, audit)
│   │           └── projects/
│   │               ├── page.tsx                              # project list
│   │               ├── new/                                  # creation wizard (Details → Review & create)
│   │               └── [projectId]/
│   │                   ├── layout.tsx                         # project shell (ProjectSidebar)
│   │                   ├── page.tsx                           # Overview (stat tiles)
│   │                   ├── datasources/                       # Data Sources (Connect)
│   │                   ├── discovery/                         # Discovery (source vs catalog, introspect)
│   │                   ├── catalog/                           # Schema Explorer (Discover + Profile)
│   │                   ├── profiling/                         # Data Profiling (coverage, profile actions)
│   │                   ├── quality/                           # Quality & Integrity
│   │                   ├── relationships/                     # Relationships
│   │                   ├── lineage/                           # Data Lineage
│   │                   ├── graph/                             # Knowledge Graph (@xyflow/react)
│   │                   ├── sqldev/                            # SQL Intelligence
│   │                   ├── kpis/                              # Business Rules & KPIs
│   │                   ├── documentation/                     # Documentation
│   │                   ├── agents-studio/                     # Agents Studio (AI Insights)
│   │                   ├── agents-workspace/                  # Agents Workspace (AI Insights)
│   │                   └── settings/                          # project settings (gear icon)
│   └── api/
│       ├── auth/{login,register,refresh,logout}/route.ts
│       ├── origin-systems/[id]/logo/route.ts
│       └── organizations/[orgSlug]/access-review/export/route.ts
├── components/
│   ├── ui/                       # in-house primitives (button, dialog, drawer, tabs, select, sortable rows/tabs, table sort…)
│   └── *.tsx                     # shared app components (header, roles tab, audit log panel, column lineage list…)
├── lib/
│   ├── api/client.ts             # apiFetch<T>: base URL, Bearer token, refresh on 401, typed errors
│   ├── api/types.ts              # shared API shapes (e.g. Paginated<T>)
│   ├── actions/                  # "use server" actions, one file per domain, all calling apiFetch
│   ├── auth/                     # tokens.ts, session.ts, require-module.ts
│   ├── discovery/ graph/ sql/ sqldev/ documentation/ utils/   # pure, separately tested logic
│   └── query-client.ts           # TanStack Query config (staleTime 10 s, retry 1, no refetch on focus)
├── hooks/                        # React Query hooks per resource (useProjects, useCatalog, useQuality…)
├── stores/                       # Zustand stores (app chrome, catalog tabs, SQL worksheet tabs)
├── types/                        # domain types (project, catalog, quality, lineage, graph, authz…)
└── e2e/                          # Playwright specs
```

Screen-specific components live next to the route that uses them (e.g. `kpis/kpis-explorer.tsx`,
`agents-studio/[workflowId]/workflow-canvas.tsx`), with their tests colocated.

The `app/(app)/orgs/[orgSlug]/projects/[projectId]/...` structure mirrors the multi-tenant model: organization,
then project, in the URL — consistent with `Organization` → `Project` in [`ARCHITECTURE.md`](../ARCHITECTURE.md).

Some route segments keep technical names (`catalog/`, `sqldev/`, `kpis/`) while the navigation shows the product
labels (Schema Explorer, SQL Intelligence, Business Rules & KPIs — see [`FRONTEND_SCREENS.md`](./FRONTEND_SCREENS.md)
§1.3). `discovery/`, `profiling/`, `quality/`, `relationships/`, `lineage/` and `graph/` read the catalog and are
guarded by the `catalog` module (a `layout.tsx` calling `requireProjectModule`, see §5); each follows the same
pattern: server `page.tsx` → client component → TanStack Query hook (`hooks/useQuality.ts`,
`useRelationships.ts`, `useLineage.ts`, `useProfiling.ts`, `useGraph.ts`; Discovery reuses `useCatalog.ts`) whose
`queryFn` calls a `"use server"` action (`lib/actions/quality.ts`, `relationships.ts`, `lineage.ts`,
`profiling.ts`, `graph.ts`) through `apiFetch`. Pure logic lives in `lib/` and is tested separately:
`lib/discovery/diff.ts` (source vs catalog), `lib/graph/layout.ts` (deterministic Knowledge Graph layout, no
layout library — rendering is `@xyflow/react`, also used by Agents Studio).

---

## 4. API client

- `lib/api/client.ts` provides a typed `apiFetch<T>(path, options)` function which:
  - prefixes `BACKEND_INTERNAL_URL`,
  - reads the httpOnly cookie and attaches the Bearer token (server-side only — Server Components, Server
    Actions, Route Handlers),
  - refreshes automatically on 401 and replays the request (when rendering a Server Component, where cookies
    cannot be written, the refreshed pair is not persisted and the middleware refreshes on the next navigation),
  - raises a normalised `ApiError` (`status`, `detail`, `code`), matching the backend's DRF error handler
    ([`BACKEND_ARCHITECTURE.md`](../backend/BACKEND_ARCHITECTURE.md) §4).
- Response types are hand-written in `types/`. The backend's OpenAPI schema (`/api/schema/`, Swagger UI at
  `/api/docs/`) is the reference when adding or changing them.

---

## 5. Data fetching & state

- **TanStack Query** for everything that comes from the API: a `useXxx` (query) / `useCreateXxx` /
  `useUpdateXxx` (mutation) set per resource in `hooks/`, with hierarchical `queryKey`s
  (`['projects', projectId, 'datasources']`) so mutations can invalidate precisely.
- **Zustand** only for UI state that does not come from the server (e.g. hiding the project sidebar in
  full-screen SQL Studio mode, open catalog and SQL worksheet tabs). A display preference that must follow the
  user across devices (e.g. a drag-reorder order, below) is *server* state — TanStack Query + the backend, not
  Zustand/`localStorage`.
- No Redux: React Query (server state) + Zustand (client state) cover this scope without duplicating server state.
- **Permissions** (specification: [`ROLES_AND_PERMISSIONS.md`](../ROLES_AND_PERMISSIONS.md)):
  `hooks/usePermissions.ts` is the **only** access point — `useProjectPermissions` / `useOrganizationPermissions`
  return a `can(module, action)`, and `types/authz.ts` holds the pure `can(grid, module, action)` function for
  server components. **The frontend decides nothing**: it reads a grid already resolved by the server
  (`my-permissions`, or `project.my_permissions` carried by the project payload) and uses it to *hide*. It never
  re-implements the matrix — that is how two rule sets silently drift apart. There is no hard-coded role
  comparison anywhere in the application. While loading, `can` answers `false`: showing an action and then
  removing it is worse than showing it a moment later, and any write is refused server-side anyway.
- **Rule without exception**: a button whose action is forbidden is **absent**, not disabled.
- **Module guard per route segment**: `lib/auth/require-module.ts` + one `layout.tsx` per module under
  `[projectId]/`. Hiding a navigation entry is not enough — a hand-typed URL would otherwise reach the screen and
  surface the API's 404 as a crash page. The guard sits at the **segment**, not in each `page.tsx`, so it covers
  every nested route of the module (KPI documents, a documentation document's editor, an agent workflow's
  canvas) without each one having to remember it. A module missing from the grid answers `notFound()`, never
  403 — the same answer as the API.
- **Generic drag-reorder**: `hooks/useUiOrder.ts` (`useUiOrder`/`useSaveUiOrder`) follows the same
  query/mutation-per-resource pattern, against `lib/actions/uiOrder.ts` and the generic backend store
  `ProjectUiOrder` ([`BACKEND_ARCHITECTURE.md`](../backend/BACKEND_ARCHITECTURE.md) §4). `lib/utils/mergeOrder.ts`
  is a pure function that merges the saved order with the current real ids (client-side staleness handling — see
  [`KPI_PROCESSING.md`](../KPI_PROCESSING.md) §14). Any screen that needs a personal, per-project persisted order
  can reuse it with its own `scope` string.

---

## 6. UI kit

- Tailwind CSS for all utility styling; `lib/utils/cn.ts` joins conditional class names.
- `components/ui/` holds the application's own primitives (`button`, `checkbox`, `dialog`, `drawer`, `input`,
  `select`, `tabs`, `stepper`, `status-pill`, `bar-chart`, `json-table`, `markdown-content`…). They are owned
  code, modified freely when a screen needs it.
- `SortableTabs` / `SortableRows` / `SortableRow` (`components/ui/`, built on `@dnd-kit`): drag-reorderable
  variants of `Tabs` and of a `<table>` body, kept separate from `Tabs` rather than added as an optional mode.
  Purely presentational — they receive an already merged `order` (`mergeOrder`) and report the new order through
  `onReorder`, never persisting it themselves. Used by the KPI screen. `SortableRow` accepts `disabled`: dragging
  is suspended (handle greyed out, never removed) while a column sort is active — see below.
- **Column sorting** (`components/ui/table-sort.tsx`): `useTableSort()` + `<SortableTh>` + `sortRows()`.
  Deliberately a hook + a `<th>` rather than a `<DataTable>` component: every table in the app writes its own
  `<table>`/`<thead>`/`<tbody>` with its classes, inline editing, drag handles and row clicks — none of that has
  to move to gain sorting. Same split as `SortableRow`, which only owns the drag mechanics.
  - Cycle **asc → desc → unsorted**. The third state is not decorative: it is the only way back to a table's
    default order (a saved drag-reorder, a backend `ordering`).
  - **Clickable area = the whole cell**: the `className` passed to `<SortableTh>` (padding, `font-medium`…)
    lands on the `<button>`, not on the `<th>`, which is reduced to `p-0`. The button (`flex w-full`) therefore
    fills the whole header, padding included — clicking anywhere in the column header sorts. The pointer cursor
    comes from the global `button` rule in `globals.css` (below).
  - `sortRows(rows, sort, accessors)` sorts on the **underlying value**, not the rendered cell (a status by its
    enum, a date by its ISO string, a counter by its number). Stable, non-mutating sort; empty values always
    last **in both directions** (an empty description is an absence of value, not a value preceding "A");
    strings compared with `numeric` + `base` so that `table_10` follows `table_2`.
  - Sorting is **a view overlay**: never persisted, never sent to the backend. On the screen whose row order is
    itself a saved preference (Business Rules & KPIs — `ProjectUiOrder`), an active sort takes precedence over
    the stored order and suspends dragging (`SortableRow disabled`); clearing the sort restores the saved order
    untouched.
- **Global pointer cursor** (`app/globals.css`, `@layer base`): Tailwind v4's preflight sets `cursor: default` on
  every `<button>`. A single rule covers `button`, `[role="button"]`, `[role="tab"]`, `summary`, `label[for]` and
  `select`, rather than a `cursor-pointer` utility on hundreds of call sites. **Disabled controls are excluded**
  (they keep the arrow). The `@layer base` placement is structural: unlayered CSS would beat *every* layered rule
  regardless of specificity and silently override the `cursor-not-allowed` / `cursor-grab` utilities of a few
  components; inside `base` it beats the preflight it corrects, and the `utilities` layer still takes precedence
  over it. See [`FRONTEND_SCREENS.md`](./FRONTEND_SCREENS.md) §0.2.

---

## 7. Environment variables (frontend)

| Variable | Scope | Usage |
|---|---|---|
| `BACKEND_INTERNAL_URL` | Server only | Django base URL used by Route Handlers, Server Components and Server Actions (default `http://backend:8000`) |
| `COOKIE_SECURE` | Server | `false` in local development (plain HTTP), `true` in production (HTTPS required for `secure` cookies) |

No variable is exposed to the browser (`NEXT_PUBLIC_*`): the browser never calls Django directly.

---

## 8. Tests

- **Unit/components**: Vitest (jsdom) + React Testing Library, colocated (`component.test.tsx` next to
  `component.tsx`). `npm test`.
- **End-to-end**: Playwright (`e2e/`, `npm run test:e2e`, base URL from `E2E_BASE_URL`; a dedicated
  `docker-compose.e2e.yml` exists for running the stack under test). Specs cover the main "spines": permissions,
  Agents Studio, Agents Workspace, workflows and documentation language.

---

## 9. Docker & deployment

- `frontend/Dockerfile`: multi-stage Node 20 build, `standalone` output.
- `docker-compose.yml`: `frontend` service (host port `FRONTEND_PORT`, default 3100) receiving only
  `BACKEND_INTERNAL_URL` and `COOKIE_SECURE`; the Traefik `proxy` service (host port `PROXY_PORT`, default 8180)
  serves pages and `/ws/*` from a single origin, which real-time features require.
