# SourceIQ — Security review

**Date:** 2026-12-20 · **Scope:** the code at this commit (backend `backend/`, BFF `frontend/`,
`docker-compose*.yml`, `ops/`, `demo/`). It replaces the earlier review of the previous codebase, which no
longer described the product.

**Method.** We read the code paths, then attacked them. Each finding below states whether it was
**verified by a test** (one that fails on the unfixed code, or that drives the attack and checks it is
refused) or **by reading** (traced in code, not executed). Dependency advisories come from `pip-audit` (run in
a throwaway backend container) and `npm audit --omit=dev`. One check was not run: a live browser exploit of
the frontend issues. Those are covered by unit tests and code reading.

SourceIQ connects to its users' databases and APIs. The most sensitive property in the product is the
**read-only guarantee**: nothing SourceIQ sends to a source may change it. §3 is therefore the longest
section.

---

## 1. Summary

| ID | Severity | Finding | Status |
|---|---|---|---|
| S-01 | **Critical** | Read-only validator bypass on PostgreSQL: sqlparse and PostgreSQL disagree on `\'`, so a "single SELECT" ran as several statements, re-enabled writes and dropped a table | **Fixed**, test |
| S-02 | **Critical** | Read-only validator bypass on SQL Server: T-SQL needs no `;`, so `SELECT 1 EXEC('…')` passed. SQL Server had no second line of defence | **Fixed**, test |
| S-03 | High | Functions that reach outside the query were allowed: `dblink_exec`, `pg_read_file`, `lo_import/export`, `set_config`, `pg_terminate_backend`, `OPENROWSET`, `OPENQUERY`, `xp_*`… | **Fixed**, test |
| S-04 | High | A *saved* SQL datasource could point at private, loopback or metadata addresses (the app's own PostgreSQL or Redis, 169.254.169.254). Only the ad hoc test was guarded | **Fixed**, test |
| S-05 | Medium | `azure_endpoint` of an LLM provider was any URL. The worker sent the prompt and the stored API key there (SSRF and key redirection) | **Fixed**, test |
| S-06 | Low | WeasyPrint followed `http(s)://` and `file://` URLs while rendering PDFs | **Fixed**, test |
| S-07 | Medium | A custom-SQL quality rule could read values from a `metadata_only` source through its error message | **Fixed**, test |
| S-08 | High | `/login?next=` open redirect, and `javascript:` execution in the app origin after login | **Fixed**, test |
| S-09 | Medium | Path traversal in the logo BFF route (`..%2F…`) turned it into a same-origin proxy for any authenticated API GET | **Fixed** (reading) |
| S-10 | Medium | No security headers (CSP `frame-ancestors`, X-Frame-Options, nosniff, Referrer-Policy, HSTS). Clickjacking was possible | **Fixed** (reading) |
| S-11 | Medium | Document preview iframe (blob, same origin) had no `sandbox` | **Fixed** (reading) |
| S-12 | High | TLS overlay left the frontend's plain-HTTP port published and `COOKIE_SECURE=false` | **Fixed**, verified with `docker compose config` |
| S-13 | Medium | Default stack (development profile, DEBUG on) published on every interface | **Fixed** (loopback by default) |
| S-14 | Medium | Behind the BFF, the per-IP login throttle was one bucket for every user. Five wrong passwords from anyone locked out everyone, and 60 token refreshes a minute logged everyone out | **Fixed**, test |
| S-15 | Medium | `API_THROTTLE_*` overrides had no floor in production (the e2e overlay's `100000/min` would be accepted) | **Fixed**, test |
| S-16 | Medium | The example passwords from `.env.example` (database, Redis, backup passphrase) were not refused at startup | **Fixed**, test |
| S-17 | High | Dependencies with known advisories: Django 5.1 (EOL), Pillow, DRF, simplejwt, cryptography, requests, sqlparse, WeasyPrint, pdfminer, langgraph-checkpoint-postgres; Next.js 15.5.22 (critical), sharp, nanoid, source-map-js | **Fixed** (bumped; full suites pass). `zod` remains (S-30) |
| S-18 | Medium | The production profile could not serve the BFF (`Host: backend` refused, internal calls 301-redirected to https). The Celery worker defaulted to the development profile | **Fixed** (reading) |
| S-19 | Medium | The backend image baked `media/` (uploaded client documents) into a layer (no `.dockerignore`) | **Fixed** |
| S-20 | Medium | Backend, worker and frontend containers run as root | Open, see §12 |
| S-21 | Medium | Traefik mounts the Docker socket | Accepted, see §12 |
| S-22 | Medium | The application connects to its own PostgreSQL as the `postgres` superuser | Open, see §12 |
| S-23 | Low | Logout after 15 min idle did not revoke the refresh token | **Fixed** (reading) |
| S-24 | Low | Login and registration CSRF through a `text/plain` form | **Fixed** (reading) |
| S-25 | Low | CSV formula injection in the access-review export | **Fixed**, test |
| S-26 | Low | WebSocket handshake had no Origin check (cookie-authenticated) | **Fixed**, test |
| S-27 | Low | Registration did not run `AUTH_PASSWORD_VALIDATORS` | **Fixed**, test |
| S-28 | Low | DNS rebinding window: validate-then-connect on SQL datasources, the agents' HTTP Tool and URL ingestion | Accepted, see §12 |
| S-29 | Low | Backup passphrase file world-readable and left behind on failure; no MAC on backups | Partly fixed |
| S-30 | Low | `zod` 3.x advisory (memory exhaustion on oversized input, client-side only) | Accepted |
| S-31 | Info | The Next middleware checks JWT expiry without verifying the signature (UX gate only; the API verifies) | Accepted |
| S-32 | Info | Query results cached in `localStorage` survive logout | Open |
| S-33 | Low | The WebSocket consumer checks project membership, not the module permission grid | Open |
| S-34 | Info | In autonomous mode, a failed Execute Query's driver error (which can quote a value) goes to the LLM | Accepted |
| S-35 | Low | Redis password on the container command line (`--requirepass`, `redis-cli -a`) | Accepted |
| S-36 | Info | No access log, no request-body size cap at the proxy | Open |
| S-37 | Info | Residual side effects a parse-time check can't stop (SQL Server sequences, `pg_advisory_lock`, heavy queries until the timeout) | Accepted, mitigated by a read-only login |
| S-38 | Info | Agents marked Legacy are readable across organizations (by design) | Accepted |

Controls re-verified and kept (referenced from code comments):

| ID | Control | Where | Verified |
|---|---|---|---|
| C-01 | `API_SECRET_KEY` / `FERNET_KEY`: empty, example, `django-insecure-*`, short or invalid values refuse the boot | `config/settings/validation.py` | test (`config/tests.py`) |
| C-02 | Production profile refuses empty `ALLOWED_HOSTS` and `FRONTEND_URL=*`; secure cookies, HSTS, nosniff, `X_FRAME_OPTIONS=DENY` | `config/settings/production.py` | reading |
| C-03 | Only backend and worker receive the Django secrets (no `env_file` elsewhere) | `docker-compose.yml` | reading |
| C-04 | Ad hoc connection test: management role, public host only, throttled, generic failure message | `datasources/views.py`, `net_guard.py` | test |
| C-05 | Every view declares its module, so a view without an authorization decision fails the suite | `authz/permissions.py`, `authz/tests.py` | test |
| C-06 | Structured security events (authorization denials, superuser break-glass) | `apps/audit` | test |
| C-07 | No endpoint answers an unauthenticated caller except auth | `DEFAULT_PERMISSION_CLASSES` | test |
| C-08 | Daily encrypted backups (AES-256-CBC, PBKDF2 600k), `FERNET_KEY` deliberately not in them | `ops/backup.sh` | reading |
| C-09 | TLS overlay: Let's Encrypt, HTTP→HTTPS redirect at the entrypoint | `docker-compose.tls.yml` | `docker compose config` |
| C-10 | OpenAPI schema gated by `SERVE_PERMISSIONS` | `config/urls.py` | test |
| C-11 | Redis requires a password; every Redis URL carries it | `docker-compose.yml` | reading |

---

## 2. Threat model in one paragraph

Users are members of organizations and projects, with roles that map onto a permission grid (module ×
view/edit/run/manage). The attackers we consider are:

- an **outsider**: no account, or a self-registered account with no membership;
- a **member of another organization** (IDOR);
- a **low-privilege member** trying to exceed their grid;
- a **content attacker** whose text reaches SourceIQ: a document, an API response, data in a client table, or
  an LLM output.

Each one targets the client databases (write or exfiltrate), the platform's own network (SSRF), the stored
secrets, and other users' sessions.

---

## 3. Read-only guarantee

### 3.1 Every path that sends SQL to a source

| Path | Entry | Goes through |
|---|---|---|
| SQL Studio preview / worksheets | `sqldev/preview.py` | `run_read_only_query` |
| Quick "top 100" preview | `catalog/views.py` `quick_preview` | `build_select_top_n` (quoted catalogue names) → `run_read_only_query` |
| Agents Studio Execute Query node | `agents_runtime/actions.py` | `run_read_only_query` |
| Autonomous agents' `execute_query` | `agents_runtime/tool_runtime.py` | `run_read_only_query` |
| Quality rules (built) and orphan checks | `catalog/quality_checks.py` | SQLAlchemy-compiled, identifiers quoted by the dialect, literals escaped by `_SafeLiteral` → `run_read_only_query` |
| Quality rules `custom_sql` | `catalog/quality_checks.py` | validated at save (`validate_rule`) **and** at run → `run_read_only_query` |
| Routines listing (views/procedures/functions) | `Connector.list_routines` | fixed catalog query → `run_read_only_query` |
| Profiling and introspection | `catalog/profiling.py`, `introspection.py` | SQLAlchemy Core `select()` built from catalogue names, never user SQL |
| API datasources | `connectors/api.py` | records fetched over HTTP, then the query runs in the DuckDB sandbox (`api/sandbox.py`), after the same validator |

The query text is the user's in three cases: worksheets, `custom_sql`, and the agents. Everything else is
built by SourceIQ.

### 3.2 S-01 — PostgreSQL: lexer disagreement (Critical, fixed)

`validate_read_only_select` split statements with sqlparse. sqlparse treats `\'` as an escaped quote inside
any string. PostgreSQL does not, because `standard_conforming_strings` has been on by default since 9.1. So:

```sql
SELECT '\'; COMMIT; SET default_transaction_read_only = off; COMMIT; DROP TABLE t; --'
```

- To the validator this was one SELECT of one string.
- PostgreSQL ran five statements.
- The `COMMIT` / `SET` pair turned the session's read-only default off, and the `DROP` ran.

This was reproduced against the test database: the table was gone. The read-only session
(`set_session(readonly=True)`) could not stop it, because the attacker's own statements undid it.

**Fix.** `readonly._neutralize(sql, dialect)` re-lexes the query with the *target database's* quoting rules.
The validator then checks the text that function returns, in which no string, quoted identifier or comment
can hide code. The rules it applies:

- standard strings with `''`, E-strings with backslash escapes, `$tag$` dollar quoting, `"…"`, nested
  `/* */`, `--` (PostgreSQL);
- `[…]` with `]]`, and `$` as code (SQL Server);
- a backslash before a quote in a plain PostgreSQL string is refused as ambiguous;
- an unterminated quote or comment is refused;
- any `;` left in that text, other than trailing, is refused, whatever sqlparse makes of it;
- control and invisible separator characters (U+200B, U+00A0, NUL…) outside quotes are refused.

Each connector passes its dialect (`Connector.sql_dialect`). When the dialect is unknown, the query must
pass both sets of rules.

### 3.3 S-02 — SQL Server: statements without `;` (Critical, fixed)

T-SQL accepts `SELECT 1 EXEC('DROP TABLE t')` as a batch of two statements. sqlparse tokenises
`EXEC(` as a name, not a keyword, so the denylist missed it. SQL Server has no read-only session, so nothing
stood behind the validator.

**Fix.**

1. On SQL Server, the words that start a side-effecting statement are refused as a keyword *or* a name:
   `EXEC`, `EXECUTE`, `WAITFOR`, `SHUTDOWN`, `KILL`, `RECONFIGURE`, `DBCC`, `BACKUP`, `RESTORE`, `DENY`,
   `CHECKPOINT`, `REVERT`, `SETUSER`, `WRITETEXT`, `UPDATETEXT`, `BULK`, `BEGIN`, `DECLARE`, `RECEIVE`, `SEND`,
   `ENABLE` and `DISABLE`. All of them are reserved in T-SQL, so no unquoted column can carry those names.
   They are not applied on PostgreSQL, where `backup` or `kill` are ordinary column names.
2. `MssqlConnector._execute_read_only` now runs inside a transaction that is always rolled back, on success
   and on failure. A write that slipped past the validator is undone. Exceptions: a sequence increment, and
   anything non-transactional.

### 3.4 S-03 — functions that reach outside the query (High, fixed)

Refused on every dialect, as a function name or a keyword (`readonly._DISALLOWED_NAMES`):

- dynamic SQL and linked servers: `sp_executesql`, `xp_*`, `OPENROWSET`, `OPENQUERY`, `OPENDATASOURCE`;
- other connections: `dblink*`, which opens a second, read-write connection, so the read-only session
  doesn't cover it;
- files: `pg_read_file`, `pg_read_binary_file`, `pg_ls_*`, `pg_stat_file`, `pg_file_*`, `lo_*`;
- other sessions and server state: `pg_terminate_backend`, `pg_cancel_backend`, `pg_reload_conf`,
  `pg_rotate_logfile`, `pg_promote`, `pg_switch_wal`, replication slots, backup control;
- `set_config`, `nextval` and `setval`;
- `query_to_xml` and `cursor_to_xml`, which run dynamic SQL inside a SELECT.

### 3.5 What every query runs under

| | PostgreSQL | SQL Server | API (DuckDB) |
|---|---|---|---|
| Parse-time validator (§3.2–3.4) | yes | yes | yes, plus `ATTACH`, `COPY`, `INSTALL`, `LOAD`, `PRAGMA`, `SET`… |
| Database-level guard | `default_transaction_read_only` session | transaction always rolled back | in-memory DB, `enable_external_access=false`, `lock_configuration` |
| Timeout | `statement_timeout` (30 s preview, 60 s checks and routines) | driver query timeout | timer + `interrupt()` |
| Row cap | app-side `fetchmany(cap+1)` | same | same |

### 3.6 The real guarantee: a login that can only read

Parse-time checks are defence in depth, not a proof. The guarantee a client should rely on is a database
login with read rights only:

- PostgreSQL: a role with `SELECT` grants, not superuser, no `pg_read_server_files`, no dblink;
- SQL Server: `db_datareader` plus `VIEW DEFINITION`, which is exactly what the demo database's
  `sourceiq_reader` uses (`demo/adventureworks/entrypoint.sh`).

The datasource form and `docs/DEMO.md` should say so. See §14.

**S-37 (accepted).** Residual side effects a parse-time check can't prevent, and that a read-only login
bounds:

- `NEXT VALUE FOR` (SQL Server sequence increment);
- `pg_advisory_lock`, held until the connection closes, which happens immediately;
- `pg_sleep` and cartesian products, bounded by the statement timeout.

### 3.7 Tests

`apps/datasources/test_readonly_guard.py`:

- 40 refused-everywhere cases, 12 SQL-Server-only cases and 14 must-pass cases, each run on every dialect;
- the S-01 payload against the real test database: refused, and the table survives;
- the read-only session refusing a `DELETE` that skips the validator;
- `statement_timeout` stopping `pg_sleep`;
- the SQL Server rollback on success and on failure (mocked driver).

The existing suites (`apps/datasources/tests.py`, `test_api_preview.py`, `sqldev/test_routines.py`,
`catalog/test_quality_checks.py`) still pass. Generated quality queries, routines queries and DuckDB previews
are not affected.

---

## 4. SSRF

Every place where a user chooses where the server connects:

| Path | Guard | Verified |
|---|---|---|
| Ad hoc connection test | `net_guard.validate_target_host`: every resolved address must be public unless the host is in `DATASOURCES_ALLOWED_PRIVATE_HOSTS` (C-04) | test |
| **Saved SQL datasource host** (S-04) | **new**: the same guard in `DataSourceSerializer._validate_sql`, on create and whenever host or port changes | test (`test_host_guard.py`, 6 cases incl. `::ffff:127.0.0.1`, a mixed public/private record, allowlisted on-prem host) |
| REST/OData base URL, `$metadata`, OpenAPI discovery | `api/http.py` resolves, refuses private addresses, **pins the validated IP** (TLS still checked against the name), follows same-origin redirects only | test (`test_api_http.py`) |
| LLM provider `azure_endpoint` (S-05) | **new**: `https://` on an Azure OpenAI host suffix only (`LLM_AZURE_ENDPOINT_SUFFIXES` to extend). Changing it already required `manage` | test (`apps/llm/tests.py`) |
| Other LLM providers | fixed SDK endpoints, no user-provided URL | reading |
| Agents' HTTP Tool | http(s) only, optional domain allowlist, every resolved IP must be public, redirects not followed, secrets resolved before validation | reading |
| URL ingestion (knowledge) | public addresses only, each redirect revalidated, one page | reading |
| PDF export (S-06) | **new**: WeasyPrint `URLFetcher(allowed_protocols={"data"}, allow_redirects=False)`. The theme fields are injected into `<style>`, but only the Django admin can edit themes, hence Low | test (`documentation/test_pdf_fetch.py`) |

**Demo and on-premises databases.** A host on the compose network or the LAN has to be declared in
`DATASOURCES_ALLOWED_PRIVATE_HOSTS`. The AdventureWorks demo declares `adventureworks` (`docs/DEMO.md`).
Datasources created directly through the ORM (`seed_demo`) skip the serializer. That is intended, because
they are operator-created.

**S-28 (accepted, Low).** SQL datasources, the HTTP Tool and URL ingestion still *validate then connect*.
An attacker controlling a DNS zone with a near-zero TTL could answer differently the second time. API
datasources pin the address and are immune. Pinning the SQL drivers (`hostaddr` for psycopg) is the
follow-up. Exploiting the window needs a `manage` role on a project, or an Agents Studio editor.

---

## 5. Authentication and authorization

**JWT.** Settings: access token 15 min, refresh 7 days, `ROTATE_REFRESH_TOKENS` and
`BLACKLIST_AFTER_ROTATION` on, HS256 with the validated `SECRET_KEY` (C-01). Logout blacklists the refresh
token. Since S-23, the BFF also does so after the access cookie has expired: it rotates first, then revokes.

**Permission grid.** `HasModulePermission(module)` resolves the project from the URL or the object and checks
the grid:

- no membership, or no `view`, gives 404;
- a missing verb gives 403;
- execution endpoints use `run`, secrets and connections use `manage`.

C-05 keeps every view declaring its module.

**Object-level scoping (IDOR).** Every object route resolves `get_project()` from the object itself, then
checks the grid. The newer routes were tested from another organization's owner, who holds every right on
their own project. All answer **404**, and nothing runs or changes:

- `projects/<id>/graph|profiling|quality-rules|quality-checks|quality|relations`;
- `quality-rules/<pk>/` (GET, PATCH, DELETE) and `quality-rules/<pk>/run/`;
- `datasources/<id>/quality-checks/run/`, `datasources/<id>/routines/` and `routines/scan/`;
- `routines/<id>/`, `query-execs/<id>/lineage/`, `datasources/<id>/`.

Body references are checked as well: a rule in one's own project pointing at another organization's table is
refused (400). See `apps/catalog/test_security.py`.

**Throttling (S-14, S-15).** Every unauthenticated call reaches the API from the BFF container. Changes:

1. The BFF forwards the browser's `X-Forwarded-For`, as set by Traefik, on login and register.
   `REST_FRAMEWORK["NUM_PROXIES"]=1` keys per-IP throttles on its last entry, so a client-written first
   entry buys nothing.
2. A new per-account login throttle (`login_account`, 30/hour) holds whatever the IP.
3. Token refresh is no longer throttled. It needs a valid signed token, and it shared one global bucket.
4. In production, `API_THROTTLE_*` values that don't parse, or that are more than 10× looser than the
   defaults, refuse the boot.

Tests: `apps/accounts/test_security.py`, `config/tests.py`.

If the frontend port is published without Traefik in front (`FRONTEND_BIND=0.0.0.0`), the forwarded address
can be forged. The per-account bound still holds.

**WebSocket.**

- The handshake is authenticated by the `access_token` cookie, or by `?token=` for non-browser clients and
  tests.
- An `AllowedHostsOriginValidator` now wraps the router (S-26).
- The consumer closes anonymous sockets (4401) and non-members (4403).
- S-33 (open): the consumer checks project membership, not the `agents_workspace` grid. A member whose role
  hides that module could still subscribe to a session's events if they know its id.

**Registration.** Registration is open. It creates a user with no membership, which can see nothing until
invited. S-27: the password validators now run (common, numeric, similar to the username, minimum 8).
There is no password reset flow (an administrator resets passwords in the Django admin), so it has no attack
surface.

---

## 6. Secrets

- **Write-only, never serialized.** Datasource passwords, API auth secrets, LLM keys and Agents Studio
  secrets are stored in Fernet fields (`config/encryption.py`) and exposed only as `write_only` inputs or
  `has_key` flags. Tested: the datasource and quality endpoints never return the stored password
  (`catalog/test_security.py`). Agents Studio secrets are tested by their own suite.
- **Not in Celery arguments.** All 30 `.delay()` call sites pass ids, provider names or user ids. Tasks
  decrypt from the database. Celery uses JSON serialization, never pickle.
- **Not in `executed_sql`.** That field holds the generated or user SQL, which never contains credentials.
- **Error messages.**
  - The ad hoc connection test returns a generic message (C-04).
  - A saved datasource's test returns the driver's text to its `manage` users, by design.
  - Quality-check `error_message` is verbatim, except for S-07 below.
- **Startup checks.** C-01 covers `API_SECRET_KEY` and `FERNET_KEY`. S-16 adds `DATABASE_URL` and the four
  Redis URLs, which now refuse the boot while they hold the `.env.example` password. `ops/backup.sh` refuses
  the example `BACKUP_PASSPHRASE`. Only setting names are reported, never values.
- **S-35 (accepted).** The Redis password is visible in the container's process list. Fixing it needs a
  generated config file. The container is reachable only on the compose network.

---

## 7. Data exposure policy

`DataSource.llm_data_exposure` (`full` / `no_sample_rows` / `metadata_only`) governs what reaches an LLM, and
at `metadata_only` what is read at all (`catalog/data_exposure.py`, `DATA_FLOW.md` §4).

| Surface | Honours the policy | Verified |
|---|---|---|
| Schema Narrator prompts | yes, built only from `Policy` output | test (existing, 16 cases) |
| Profiling (SQL and API) | `metadata_only` issues no sample or distinct query | test (existing) |
| Quality-check sample values | `_samples` reads none at `metadata_only` | test (existing) |
| **Quality-check messages (S-07)** | **new**: "not a number" no longer echoes the value. At `metadata_only`, a custom-SQL rule's driver error is replaced by its class name, because PostgreSQL quotes the offending value (`invalid input syntax … "<value>"`) | test (`catalog/test_security.py`) |
| Autonomous agents | the history sent to the model holds row counts and column names only (`reasoning._summarize_output`). S-34: a failed query's error text is included, and a crafted query could make it quote a value | reading |
| Agents Studio workflows | prompts are user-written. Documented exception (`DATA_FLOW.md` §8) | — |
| Project graph, exports, preview screen | show stored catalogue and profiling data to project members, not to an LLM. At `metadata_only` none was collected | reading |

---

## 8. Injection and XSS

- **SQL built by SourceIQ.**
  - Identifiers are always quoted by the dialect's preparer.
  - Rule values are escaped per dialect: PostgreSQL uses `E''` when a backslash is present, SQL Server
    uses `N''`.
  - `_SafeLiteral` keeps `x'); DROP TABLE t; --` inside its literal (test).
  - Since S-01, the re-lexing validator also runs over generated queries.
- **Document export.**
  - The HTML template is `{% autoescape on %}`. Its only `|safe` is the diagram SVG, whose labels are
    escaped (`documentation/diagrams.py`).
  - DOCX is generated through python-docx objects, not markup.
  - PDF: S-06.
- **Frontend rendering.**
  - There is no `dangerouslySetInnerHTML` anywhere.
  - Markdown uses `react-markdown` with `remark-gfm` only, so no raw HTML. Its default `urlTransform` strips
    `javascript:`.
  - React 19 blocks `javascript:` in `href`.
  - The document preview iframe is now `sandbox="allow-same-origin"` (S-11): scrolling still works and
    scripts can't run.
- **CSV.** The access-review export prefixes `= + - @ \t \r` cells with `'` (S-25, test). No other
  CSV/XLSX export exists.
- **Prompt injection.**
  - Mitigated: tools are granted per charter (deny by default); SQL from a model goes through the same
    validator; autonomous history is summarised; citations are checked verbatim; identifiers are resolved in
    Python after the model.
  - Inherent: client documents and API data can steer a model's *answers*. A model cannot get a write past
    §3, but it can be misled. `DATA_FLOW.md` §8.5 states this.

---

## 9. Infrastructure

- **Published ports (S-12, S-13).**
  - The base stack now binds `127.0.0.1` for the proxy and the frontend (`PROXY_BIND`, `FRONTEND_BIND` to
    open them deliberately).
  - PostgreSQL, Redis and the backend are not published.
  - The TLS overlay uses `ports: !reset []` on the frontend (it used to be `[]`, which Compose *merges*),
    `ports: !override` on the proxy, and forces `COOKIE_SECURE=true`.
  - Verified with `docker compose -f docker-compose.yml -f docker-compose.tls.yml config`.
- **Profiles (S-18).**
  - `.env.example` ships `config.settings.development` for local use.
  - `production.py` now adds the internal API host (`INTERNAL_API_HOSTS`, default `backend`) to
    `ALLOWED_HOSTS` and exempts `^api/` from the HTTPS redirect. Both apply because the BFF calls the API
    over the internal network.
  - `celery.py` defaults to production, like `asgi.py` and `wsgi.py`.
  - The `ENVIRONMENT` variable is informational only. Nothing reads it.
- **Traefik.** The dashboard and API are off, `exposedbydefault=false`, and a project constraint applies.
  The Docker socket is mounted (S-21).
- **Images.**
  - `backend/.dockerignore` now keeps `media/`, `__pycache__`, `.env*` and scratch files out (S-19).
  - The root `.env` was never in a build context.
  - The base images are not pinned by digest. Node 20 is past end of life, so moving to Node 22 is a
    follow-up.
- **Backups (C-08, S-29).**
  - The passphrase file is now created with `umask 077` and removed by a trap on any exit.
  - The example passphrase is refused.
  - Still open: AES-CBC has no MAC (tampering isn't detected), and backups sit on the same host. Copy them
    offsite (`OPERATIONS.md` §2).
- **Logging (S-36).** No request bodies or headers are logged (verified by grep). There is also no access
  log, and Traefik has no body-size limit.

---

## 10. Frontend BFF

- **Cookies.** `httpOnly`, `sameSite=lax`, `path=/`, `secure` driven by `COOKIE_SECURE` (forced on under
  TLS). No token reaches client JavaScript: there are no `NEXT_PUBLIC_*` secrets, and login answers 204 with
  no body.
- **S-08.** `lib/auth/safe-next.ts` reduces `?next=` to a same-origin path. It is applied in the login page
  and again before `router.push`. It refuses `//host`, `/\host`, absolute URLs, `javascript:`, `data:` and
  control characters (test: `lib/auth/safe-next.test.ts`, 14 cases). The middleware's public-path match is
  now exact.
- **S-09.** The logo route accepts numeric ids only, passes through image content types only, and adds
  `nosniff` and a sandboxing CSP.
- **S-10.** `next.config.ts` sends a structural CSP on every response:
  - CSP: `frame-ancestors 'self'; object-src 'none'; base-uri 'self'; form-action 'self'`;
  - `X-Frame-Options: SAMEORIGIN`, `X-Content-Type-Options: nosniff`, `Referrer-Policy`,
    `Permissions-Policy`, HSTS;
  - `poweredByHeader: false`.

  A nonce-based `script-src` is the follow-up. Next's inline bootstrap needs nonces.
- **S-24.** The login and register routes require `Content-Type: application/json`, which a cross-site form
  cannot send without a preflight.
- **Server actions.** All of them call the API with the caller's own token, under Next's built-in Origin
  check. None takes a URL or host. Path segments built from string ids (e.g. `orgSlug`) are informational: the
  caller can only reach what their own token allows.
- **S-31, S-32.** See §1.

---

## 11. Dependencies

**Bumped (S-17).** The full backend and frontend suites pass on the new versions.

| Package | From | To |
|---|---|---|
| Django | 5.1.15 (EOL) | 5.2.20 (LTS) |
| djangorestframework | 3.15.2 | 3.18.3 |
| djangorestframework-simplejwt | 5.3.1 | 5.5.1 |
| Pillow | 12.3.0 | 13.0.0 |
| cryptography | 44.0.0 | 51.0.1 |
| requests | 2.32.3 | 2.34.2 |
| sqlparse | 0.5.3 | 0.6.1 |
| WeasyPrint | 60.2 | 70.0 |
| pydyf | 0.10.0 | 0.13.0 |
| pdfplumber (pulls pdfminer.six ≥ 20251230) | 0.11.4 | 0.11.11 |
| langgraph-checkpoint-postgres | 3.1.0 | 3.1.3 |
| daphne (pulls twisted and autobahn) | 4.1.2 | 4.2.3 |
| next and eslint-config-next | 15.5.22 | 15.5.31 |
| sharp override | ^0.35.3 | ^0.35.5 |
| nanoid and source-map-js (lockfile) | — | patched |

The Docker image must be rebuilt (`docker compose build backend celery frontend`) for the new Python pins to
take effect.

**Remaining.**

- `zod` 3.x (S-30): the fix is zod 4, a breaking change. Its impact is memory exhaustion in the user's own
  browser on oversized input.
- `orjson` (transitive): an advisory with no fixed release listed.

---

## 12. Accepted risks and open items

| ID | Why it stays, and what to do |
|---|---|
| S-20 containers as root | Changing the user breaks writes to bind-mounted `media/` on Linux hosts, and needs testing on the real stack. Recommended: `USER app` (uid 10001) in the backend image with a chowned named volume, `USER node` in the frontend image. |
| S-21 Docker socket in Traefik | The Docker provider needs it. The alternative is a socket proxy (a new image) or the file provider. Traefik is the only container with it, and it runs no application code. |
| S-22 app connects as superuser | A deployment step, not code. Create a role that owns only the `sourceiq` database, and keep `postgres` for migrations and backups (`OPERATIONS.md`). |
| S-28 DNS rebinding | See §4. Pinning for SQL drivers is the follow-up. |
| S-30 zod | See §11. |
| S-31 middleware JWT signature | UX gate only. Every API call verifies the token. |
| S-32 localStorage results | Clear the `json-view` keys on logout. |
| S-33 WebSocket grid | Check `can(grid, AGENTS_WORKSPACE, VIEW)` in `consumers._is_member`. |
| S-34 error text to LLM | A failed query's error is useful to the agent. Withholding it at `metadata_only`, like S-07, is the follow-up. |
| S-35 Redis password in argv | Compose-network only. A generated config file would remove it. |
| S-36 access log, body size | Enable the Traefik access log and `buffering.maxRequestBodyBytes` in production. |
| S-37 residual side effects | A read-only login (§3.6). |
| S-38 Legacy agents readable across organizations | A product decision: Legacy agents are shared templates. Editing stays organization-scoped (`agents_studio/permissions.py`). |

---

## 13. Verified by test vs by reading

**By test** (new tests in brackets):

- **Read-only validator and database guards** (`datasources/test_readonly_guard.py`): validator bypasses and
  database-level guards, including the S-01 payload against real PostgreSQL.
- **Saved datasource host guard** (`datasources/test_host_guard.py`).
- **Cross-organization IDOR on the newer routes, and secrets absent from responses**
  (`catalog/test_security.py`).
- **Quality-check value leak** (`catalog/test_security.py`).
- **Throttling behind the BFF and the registration password policy** (`accounts/test_security.py`).
- **Startup URL checks, throttle-rate validation and WebSocket Origin wrapping** (`config/tests.py`).
- **Azure endpoint** (`llm/tests.py`).
- **PDF fetcher** (`documentation/test_pdf_fetch.py`).
- **CSV injection** (`authz/test_csv_injection.py`).
- **`?next=` sanitizing** (`frontend/lib/auth/safe-next.test.ts`).
- **Compose port merging**: `docker compose … config`.

**By reading:**

- the security headers, logo route, iframe sandbox, logout revocation and JSON-only auth routes (no BFF
  route-handler test harness exists);
- the production-profile host and redirect changes;
- backups;
- Celery arguments;
- the template escaping and markdown rendering;
- the DNS rebinding analysis.

---

## 14. Operator checklist

1. Give SourceIQ a **read-only login** on every source (§3.6).
2. Run the **production profile** behind the **TLS overlay**. Set `ALLOWED_HOSTS`, `FRONTEND_URL` and
   `PROXY_DOMAIN`.
3. Generate every secret in `.env`. The boot refuses the example values.
4. Declare on-premises or compose-network sources in `DATASOURCES_ALLOWED_PRIVATE_HOSTS`, one host at a time.
5. Use a non-superuser PostgreSQL role for the application (S-22), and copy backups offsite (S-29).
6. Rebuild the images after pulling: dependency pins changed (§11).
