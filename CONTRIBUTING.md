# Contributing to SourceIQ

Thanks for your interest in SourceIQ! Bug reports, documentation fixes, new
connectors and features are all welcome. This guide explains how to set up a
development environment, run the tests and what a change needs before it can
be merged.

By participating you agree to follow our [Code of Conduct](./CODE_OF_CONDUCT.md).
Security issues must **not** be reported in public issues — see
[SECURITY.md](./SECURITY.md).

## Before you start

- For anything larger than a small fix, open an issue first so the approach can
  be discussed. Check [`docs/ROADMAP.md`](./docs/ROADMAP.md) — the idea may
  already be planned.
- Read [`docs/ARCHITECTURE.md`](./docs/ARCHITECTURE.md). The documents listed in
  [`CLAUDE.md`](./CLAUDE.md) (architecture, backend and frontend conventions,
  screens) are authoritative: a change follows them, or updates them in the
  same pull request with a justification.

## Development setup

Requirements: Docker with Docker Compose v2, Git. For working outside the
containers: Python 3.11 and Node.js 20.

```bash
git clone <your fork URL> sourceiq && cd sourceiq
cp .env.example .env
# Fill in the generated values described in .env.example:
# POSTGRES_PASSWORD (and the same password in DATABASE_URL), REDIS_PASSWORD
# (and in the four redis:// URLs), API_SECRET_KEY, FERNET_KEY, BACKUP_PASSPHRASE.
docker compose up -d --build --wait
```

The app is served at `http://localhost:8180` (Traefik proxy, `PROXY_PORT`).
Create an account from the sign-up page, then an organization and a project.
To explore with sample data, see [`docs/DEMO.md`](./docs/DEMO.md).

The backend runs Django + DRF (ASGI, Channels) with a Celery worker; the
frontend is Next.js 15 (App Router) talking to the API through its own
server-side BFF. PostgreSQL stores SourceIQ's metadata; Redis is the Celery
broker, the Channels layer and the cache.

## Running the tests

### Backend

The suite needs a real PostgreSQL (some tests execute read-only queries against
it) and runs through the project's test runner (`config.test_runner`). The
simplest way is inside the backend image, against the compose database:

```bash
docker compose run --rm backend python manage.py test --noinput --parallel 1
# one app or class:
docker compose run --rm backend python manage.py test apps.catalog --noinput --parallel 1
# models and migrations must stay aligned:
docker compose run --rm backend python manage.py makemigrations --check --dry-run
```

To iterate on code without rebuilding the image, mount your working copy:
`docker compose run --rm -v "$PWD/backend:/app" backend python manage.py test …`.

Outside Docker: `pip install -r backend/requirements-dev.txt` (WeasyPrint needs
the Pango/Cairo system libraries listed in `backend/Dockerfile`), point
`DATABASE_URL` and the Redis URLs at local services, set `API_SECRET_KEY` and
`FERNET_KEY`, then run `python manage.py test` from `backend/`.

### Frontend

```bash
cd frontend
npm ci
npx tsc --noEmit   # type-check
npm run lint       # ESLint
npm test           # Vitest unit/component tests
```

### End-to-end (Playwright)

The e2e suite runs against the full compose stack. The `docker-compose.e2e.yml`
overlay lifts the API rate limits (the suite registers and logs in many users
per minute) — never use it for a real deployment.

```bash
docker compose -f docker-compose.yml -f docker-compose.e2e.yml up -d --build
cd frontend
npx playwright install chromium
E2E_BASE_URL=http://localhost:8180 npm run test:e2e -- --workers=1
```

CI (`.github/workflows/ci.yml`) runs the backend and frontend checks on every
pull request; the e2e job can be started manually (`workflow_dispatch`).

## Conventions

These are enforced by tests or review; the details are in
[`docs/backend/BACKEND_ARCHITECTURE.md`](./docs/backend/BACKEND_ARCHITECTURE.md)
and [`docs/frontend/FRONTEND_ARCHITECTURE.md`](./docs/frontend/FRONTEND_ARCHITECTURE.md).

- **Every view declares its permission module.** Authorization is a
  module × verb matrix ([`docs/ROLES_AND_PERMISSIONS.md`](./docs/ROLES_AND_PERMISSIONS.md));
  each DRF view uses `HasModulePermission(Module.X)`. A routed view without a
  module raises `ImproperlyConfigured`, and
  `apps.authz.tests.EveryViewDeclaresItsModuleTests` fails the build. A new
  module means an entry in `authz/enums.py`, `authz/recommended.py` and a seed
  migration.
- **Connectors are read-only.** Nothing ever writes to an analysed source. Every
  query goes through `Connector.run_read_only_query`, which validates it
  (`validate_read_only_select`: a single SELECT/WITH) before the connector runs
  it, with a row cap and a timeout. Don't add a code path that bypasses it.
- **Bounded impact on sources.** Profiling, previews and checks are capped and
  time-limited; keep new source-facing features that way.
- **Secrets stay encrypted.** Credentials and API keys use `EncryptedTextField`
  and are never returned by the API. Sampled values may only reach an LLM prompt
  through the data-exposure policy (`catalog/data_exposure.py`).
- **AI output is a proposal.** Generated descriptions, relationships and
  insights stay proposals until a human validates them.
- **Organization scoping.** Querysets are scoped to the caller's organization
  and project; tests cover cross-organization access for new endpoints.
- **Docs must stay true.** If a change makes a document outdated (new screen,
  new endpoint, new behaviour), update it in the same pull request. Docs are
  written in English and describe current behaviour.
- **Tests come with the change**: backend tests next to the app
  (`tests.py` / `test_*.py`), Vitest tests next to the component, and an e2e
  spec when a user journey changes.

## Pull requests

1. Fork the repository and create a branch from `main`.
2. Keep pull requests focused; one topic per PR.
3. Make sure the backend tests, `makemigrations --check`, and the frontend
   type-check, lint and tests pass locally.
4. Describe what changed and why, and how you tested it (the PR template
   lists the checks).
5. Write commit messages in the imperative mood ("Add OData $expand support").

By submitting a contribution you agree that it is licensed under the
[MIT License](./LICENSE) of this project.
