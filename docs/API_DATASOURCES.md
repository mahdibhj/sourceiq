# API data sources (REST and OData)

SourceIQ can connect to an HTTP API as well as to a SQL database. A REST (JSON) or OData service
becomes a data source like any other: its resources are catalogued as tables, profiled, documented
by the agents and queried from SQL Dev.

- Django apps: `apps.datasources` (almost everything), `apps.catalog`, `apps.sqldev` (the dialect only).
- Frontend route: `/orgs/[orgSlug]/projects/[projectId]/datasources`.
- Related docs: [`ARCHITECTURE.md`](./ARCHITECTURE.md),
  [`backend/BACKEND_ARCHITECTURE.md`](./backend/BACKEND_ARCHITECTURE.md),
  [`frontend/FRONTEND_SCREENS.md`](./frontend/FRONTEND_SCREENS.md), [`SQL_DEV.md`](./SQL_DEV.md),
  [`CATALOG_APP.md`](./CATALOG_APP.md), [`DATA_FLOW.md`](./DATA_FLOW.md),
  [`SECURITY_REVIEW.md`](./SECURITY_REVIEW.md).

Three design choices frame the whole feature:

1. **REST (JSON) and OData (v4, and v2 for reading).** OData is the interface of SAP Business One
   (Service Layer) and Dynamics 365 / Dataverse, two systems listed in `origin_systems`.
2. **Ephemeral preview.** API data is read when a preview runs, processed in memory, then
   discarded. Nothing is stored at rest — exactly as for a SQL database.
3. **DuckDB is the "native dialect" of an API source in SQL Dev.** An API has no SQL dialect;
   DuckDB running over the API's real records, flattened, is the closest honest equivalent
   (see §10 and [`SQL_DEV.md`](./SQL_DEV.md)).

---

## 1. Principle: an API becomes a catalog like any other

The modules downstream of a data source do not depend on SQL. They depend on **two contracts**:

| Contract | Consumers |
|---|---|
| **The catalog**: `DsTable` / `DsColumn` / `TableRelation` | Catalog, Schema Narrator, Relationship Interpreter, readiness, Knowledge, KPI lineage, SQL Dev (relevant tables, identifier validation), Quality & Integrity, Relationships, Documentation |
| **A read-only executor**: `run_read_only_query` / `build_select_top_n` (`datasources/connectors/`) | SQL Dev (Preview/Run), SQL Studio ("Select top 100 rows"), Agents Studio (Execute Query), autonomous agents |

An API source that fulfils both contracts works **unchanged** in every module above. The API
feature is therefore about how those contracts are fulfilled:

```
             REST / OData API
                    │  GET, paginated, capped (§4)
                    ▼
     JSON records ──── flattening (§7) ────▶ relational tables
                    │                                        │
       introspection│(Celery)                     preview    │(synchronous, in memory)
                    ▼                                        ▼
     DsTable / DsColumn / TableRelation         in-memory DuckDB ──▶ SELECT ──▶ rows
       (metadata only, §5–§8)                     (discarded after the query, §9)
```

SourceIQ does **not** translate SQL into HTTP calls (in the style of Steampipe or CData). That
approach is far more complex and fragile from one API to the next; SQL over the flattened shape of
§7 is enough to understand and query an API's data.

---

## 2. Scope

**Supported:**

- REST returning JSON, read-only (`GET`).
- OData v4 (JSON) and OData v2 (JSON, verbose `d.results` format), read-only. OData v3 is refused
  explicitly.
- Authentication: none, API key (header or query parameter), static bearer, basic, OAuth2
  *client credentials*, and session login (SAP B1 Service Layer).
- Pagination: none, page number, offset/limit, cursor, `Link` header, "next" URL in the body, and
  OData server-driven paging (`@odata.nextLink` / `__next`).
- Discovery: manual endpoint entry, import of an **OpenAPI 3** spec (JSON or YAML), reading the
  OData **`$metadata`** document.

Not supported: see "Not yet implemented" at the end of this document.

---

## 3. Data model

### 3.1 `DBType` — a connector type, not only a SQL engine

`DBType.kind` is `sql` | `api` (default `sql`). Migration `datasources.0003_seed_db_types` seeds
four active types:

| name | code | kind | driver | default_port |
|---|---|---|---|---|
| PostgreSQL | `postgresql` | `sql` | `postgresql+psycopg2` | 5432 |
| MSSQL | `mssql` | `sql` | `mssql+pymssql` | 1433 |
| REST API | `rest_api` | `api` | `http` | 443 |
| OData | `odata` | `api` | `odata` | 443 |

The model keeps the name `DBType` even though it now describes connectors in general.

### 3.2 `DataSource` — SQL fields are optional

`host`, `port`, `database_name` and `username` are `blank=True` (`port` is also `null=True`);
`password_encrypted` accepts an empty string. The serializer validates by `db_type.kind`: the SQL
fields are **required** for `kind=sql` and refused for `kind=api`. A data source cannot switch
family (SQL ↔ API); a new one must be created.

Everything else on `DataSource` applies unchanged to an API source: `description`,
`origin_system`, `use_unreviewed_insights`, **`llm_data_exposure`**, `connection_status`,
`last_sync_at`.

### 3.3 `ApiConnection` — one-to-one with `DataSource`

API-specific configuration lives in its own model rather than in empty columns on every SQL source.

| Field | Type | Notes |
|---|---|---|
| `datasource` | O2O → `DataSource` | `related_name="api_connection"`, CASCADE |
| `base_url` | URL | `https://` required; `http://` refused except for a host in `DATASOURCES_ALLOWED_PRIVATE_HOSTS`. Credentials in the URL (`https://user:pw@…`) are refused |
| `auth_type` | Choice | `none` / `api_key` / `bearer` / `basic` / `oauth2_client_credentials` / `session_login` |
| `auth_params` | JSON | The **non-secret** part of authentication: key header/parameter name, `token_url`, `client_id`, `scope`, `login_path`, `logout_path`, `company_db`, `username`… Keys that look like a secret (`password`, `client_secret`, `token`…) are refused, since this field is stored and returned in clear. `login_path` and `logout_path` must be relative |
| `auth_secret_encrypted` | `EncryptedTextField` | The **secret** part only (key, token, password, `client_secret`). `write_only` in the API, never read back, never in a prompt — same treatment as `password_encrypted`. The read-only boolean `has_auth_secret` tells the form that a secret is stored, without revealing it |
| `default_headers` | JSON | Fixed, non-secret headers (`Accept`, `Prefer: odata.maxpagesize=…`). `Authorization`, `Cookie` and `Proxy-Authorization` are **refused**: a secret must go through `auth_secret_encrypted` |
| `ca_certificate` | Text, blank | PEM of a private certificate authority (on-premise SAP B1 often uses an internal certificate). TLS verification is **never** disabled: the client's CA is added, verification is not turned off. A PEM containing a private key is refused |
| `odata_version` | Choice, blank | `4` / `2` — detected by the connection test, not entered |
| `health_path` | Char, blank | REST only: path called by "Test connection". Empty = `base_url` itself |
| `created_at` / `updated_at` | | |

Validation lives in `apps/datasources/api/config.py` as pure functions (no Django). The cross-check
on authentication (required params, secret present) applies to the **merged state** (stored values
plus request), so a PATCH that only changes the secret does not fail for lack of `auth_type`.
Errors are flattened by `config/exceptions.py` into `{"detail": str, "code"}`, so messages always
name the offending field.

### 3.4 `ApiEndpoint` — one resource of the API

The API equivalent of "a table visible in the database". It feeds the "tables to introspect"
picker, as `get_schema_preview` does for a SQL database.

| Field | Type | Notes |
|---|---|---|
| `datasource` | FK → `DataSource` | `related_name="api_endpoints"` |
| `name` | Slug | Becomes `DsTable.table_name`. Unique per data source |
| `group` | Slug | Becomes `DsTable.schema_name`. Default `api` for REST; the normalized `EntityContainer` name for OData |
| `path` | Char | Relative to `base_url` (`/v1/orders`, `BusinessPartners`) |
| `query_params` | JSON | Fixed, non-secret parameters (`status=active`, `$filter=…`, `$select=…`) |
| `records_path` | Char, blank | Path to the record array in the response (`data.items`). Empty = the response *is* the array. Always empty for OData, which derives it (`value` / `d.results`) |
| `pagination` | JSON | `{"type": "none" \| "page" \| "offset" \| "cursor" \| "link_header" \| "next_url" \| "odata", …params}` (§4.3) |
| `primary_key` | JSON (list) | Field paths forming the key (`["id"]`, `["DocEntry"]`). OData: read from `<Key>` and rewritten at each introspection |
| `incremental_field` | Char, blank | Date or version field of the resource (documentation only; not used by the preview) |
| `total_path` | Char, blank | REST: path to a total record count if the API returns one. Feeds `DsTable.row_count` |
| `odata_entity_type` | Char, blank | Qualified `EntityType` name for OData; rewritten at each introspection |
| `source` | Choice | `manual` / `openapi` / `odata_metadata` |
| `is_active` | Bool | |
| `created_at` / `updated_at` | | |

Two rules on endpoints:

- **Renaming (`name`, `group`) is blocked** once a table has been catalogued from the endpoint,
  because those two fields *are* the table's names.
- **Deleting an endpoint keeps its tables** in the catalog and only removes the bindings. Removing
  tables is the job of the introspection picker, with its confirmation.

### 3.5 `ApiTableBinding` — which table comes from where in the JSON

One endpoint can produce several `DsTable`s: its root table plus one child table per nested array
(§7). The preview must know which endpoint to call and which part of the JSON to extract for each
table a query names. This model records it, without adding API fields to `catalog`'s models.

| Field | Type | Notes |
|---|---|---|
| `ds_table` | O2O → `catalog.DsTable` | `related_name="api_binding"`, CASCADE: deleting the catalog table deletes its binding |
| `endpoint` | FK → `ApiEndpoint` | `related_name="table_bindings"`, CASCADE |
| `json_path` | Char | `""` for the root table; `lines`, `lines.taxes`… for a child table |
| `parent` | FK → `ApiTableBinding`, null | The table this one is a child of |
| `layout` | JSON | `{"array_path": [...], "columns": {name: [keys]}}` — where each column's value is read in the JSON (§7.1) |

---

## 4. Connector registry

### 4.1 Interface

`apps/datasources/connectors/` is a package:

- `readonly.py`: `validate_read_only_select`, `_json_safe`, `UnsafeQueryError` and the constants
  (`PREVIEW_ROW_CAP`, `PREVIEW_TIMEOUT_SECONDS` = 30…);
- `base.py`: `Dialect` and `Connector`;
- `sql.py`: `SqlConnector`, `PostgresConnector`, `MssqlConnector`;
- `api.py`: `ApiConnector`, `RestApiConnector`, `ODataConnector`, `detect_odata_version`;
- `__init__.py`: `get_connector(datasource)` and the public functions.

`get_connector` chooses by `db_type.kind`, then by `db_type.code`. Its shape:

```python
class Connector:
    dialect: Dialect                     # code ("mssql", "postgresql", "duckdb") + label
    default_schema / system_schemas
    extra_disallowed_keywords
    def test_connection(self) -> tuple[bool, str]: ...
    def list_objects(self) -> list[dict]: ...          # [{"schema_name", "tables": [...]}] — the introspection picker
    def introspect(self, tables=None) -> None: ...     # writes DsTable / DsColumn / TableRelation
    def profile_table(self, ds_table) -> None: ...
    def run_read_only_query(self, sql, row_limit, timeout_seconds) -> dict: ...   # concrete, see below
    def _execute_read_only(self, sql, row_limit, timeout_seconds) -> dict: ...    # overridden per connector
    def build_select_top_n(self, schema_name, table_name, n) -> str: ...
```

- **`run_read_only_query` is concrete in `Connector`**: it validates the SQL, calls
  `_execute_read_only` (the only method each connector overrides), then applies `_json_safe`. No
  connector can bypass the guard, including a direct call to
  `get_connector(ds).run_read_only_query(...)`.
- `SqlConnector.introspect` and `profile_table` delegate to the SQLAlchemy implementations kept in
  `catalog` under explicit names (`sql_schema_preview`, `introspect_sql_datasource`,
  `profile_sql_table`). `catalog` no longer tests `db_type.code`: the default schema and system
  schemas are connector attributes. Imports of `catalog` in `sql.py` are local, because `catalog`
  already imports `datasources.connectors`.
- **An unknown SQL type gets a generic `SqlConnector`**, which still introspects and profiles
  through SQLAlchemy but answers "Unsupported database type" for the test, preview and top N.
  An unknown `api` code gets the base `Connector`, which answers the same message rather than
  handing a URL to SQLAlchemy as if it were a driver.
- The public functions (`connectors.run_read_only_query(datasource, …)`, `test_connection`,
  `build_select_top_n`, `catalog.introspection.get_schema_preview`, `catalog.tasks.*`) keep their
  signatures and delegate to the connector; callers (`sqldev`, `catalog/views.py`,
  `agents_runtime`) are connector-agnostic.

---

## 5. Shared HTTP client (`apps/datasources/api/http.py`)

Every request to a client's API goes through one client (`ApiClient`), for the same reason
`config/network.py` has a single predicate: a duplicated security check eventually diverges.
`api/fetch.py` (`fetch_records`) handles pagination and record extraction on top of it.

### 5.1 SSRF protection

An API data source is a user choosing a URL the server will call — one of the host-choosing
surfaces listed in `config/network.py`. It follows the same rules, **on every request**:

- the host is resolved and **every** resulting address must pass `is_blocked_ip`, unless the host
  is in `DATASOURCES_ALLOWED_PRIVATE_HOSTS` (same list and semantics as `net_guard.py`: an
  on-premise SAP B1 reachable over VPN is a legitimate, explicitly declared case);
- **address pinning**: `_PinnedAdapter.send` resolves and validates the host, then sends the
  request **to the validated IP** with the real `Host` header, so a different DNS answer between
  check and connect (DNS rebinding) cannot bypass the check.
  `build_connection_pool_key_attributes` (the requests 2.32 extension point) gives the urllib3
  pool the real host name as `server_hostname` and `assert_hostname`, so SNI and certificate
  verification are done against the name, not the IP;
- redirects are followed manually (at most `MAX_REDIRECTS` = 3) and **only to the same origin**
  (scheme, host, port). An API that redirects to a third-party CDN fails with a message saying so;
- **a next-page URL supplied by the API** (`@odata.nextLink`, `Link` header, `next` field) must
  stay on **the same scheme, host and port** as `base_url`, otherwise it is refused: an API
  response can never point the server elsewhere;
- `token_url` (OAuth2) also goes through the SSRF check. For Entra ID, the host
  `login.microsoftonline.com` is public and passes normally;
- **no implicit cookies**: the requests session's cookie jar blocks every domain, and
  `trust_env=False` ignores proxy settings and `.netrc`. The only cookie ever sent is a
  `session_login` cookie, in an explicit header, and only to the API's origin.

### 5.2 Authentication

| `auth_type` | Behaviour |
|---|---|
| `none` | — |
| `api_key` | Header or query parameter whose name is in `auth_params` |
| `bearer` | `Authorization: Bearer <secret>` |
| `basic` | `auth_params.username` + secret |
| `oauth2_client_credentials` | `POST token_url` (`client_id`, `client_secret`, `scope`), then bearer. **One token per operation** (one preview = one token): no shared cache, so no token is stored anywhere. The token request carries neither `default_headers` nor the API key |
| `session_login` | `POST login_path` with a JSON body built from `auth_params` and the secret. The returned cookies are kept **for the operation only**; then `logout_path` is called if declared (a failed logout does not block). This is SAP B1 Service Layer's mode (`/b1s/v1/Login` → `B1SESSION`, `ROUTEID`) |

The authentication `POST`s (token, login, logout) are the **only** `POST`s SourceIQ sends to a
client's API. They can never be configured to read data.

**Private CA**: the client's PEM is **added** to the public `certifi` bundle in a temporary file
deleted at the end of the operation. It does not replace the bundle, since one operation may also
call Entra ID.

### 5.3 Pagination

| `type` | Parameters | Stops when |
|---|---|---|
| `none` | — | a single request |
| `page` | `page_param`, `size_param`, `page_size`, `first_page` (0 or 1) | empty or short page |
| `offset` | `offset_param`, `limit_param`, `page_size` | same |
| `cursor` | `cursor_param`, `cursor_path` (where to read the next cursor in the response) | cursor missing or empty |
| `link_header` | — (`rel="next"`) | no `next` link |
| `next_url` | `next_path` (body field holding the next URL) | field missing or empty |
| `odata` | — (`@odata.nextLink` in v4, `d.__next` in v2) | same |

For OData, the page size is requested through `Prefer: odata.maxpagesize` (v4, at most
`ODATA_MAX_PAGE_SIZE` = 1 000) or `$top` (v2); the server may page more finely than requested.

**Knowing whether a sample is complete.** `fetch_records` asks OData for `$top = cap + 1`: a server
that stops at `$top` sends no next link, so only the extra record shows that the sample is not the
whole set. The same rule applies to every pagination type: a last page that exceeds the cap yields
`complete=False`.

### 5.4 Caps — in records and bytes, not pages

Caps are expressed first in **records** and **bytes**. A page limit means nothing from one API to
the next: SAP B1 Service Layer returns 20 records per page by default, other APIs 1 000.

| Constant (`api/limits.py`) | Value | Use |
|---|---|---|
| `REQUEST_TIMEOUT_SECONDS` | 20 | per HTTP request |
| `MAX_PAGE_BYTES` | 10 MB | per response; beyond it, reading stops and the operation fails with a clear message |
| `MAX_TOTAL_BYTES` | 50 MB | per operation |
| `MAX_PAGES` | 50 | guard against a looping pagination |
| `MAX_REDIRECTS` | 3 | same-origin redirects |
| `INTROSPECTION_SAMPLE_RECORDS` | 500 | REST schema inference (§6.2) |
| `PROFILING_SAMPLE_RECORDS` | 5 000 | profiling (§8) |
| `PREVIEW_SAMPLE_RECORDS` | 10 000 | per endpoint, for a preview (§9) |
| `QUICK_PREVIEW_RECORDS` | 100 | "Select top 100 rows" |
| `MAX_RETRY_AFTER_SECONDS` | 10 | see below |
| `ODATA_MAX_PAGE_SIZE` | 1 000 | `Prefer: odata.maxpagesize` |

A `429` or `503` with `Retry-After` ≤ 10 s is retried **once**. Beyond that the operation fails and
the error mentions the rate limit: an interactive request never waits long.

`ApiClient` also accepts `budget_seconds`, a global deadline for the operation; the preview uses it
for the shared HTTP + query budget (§9.2).

### 5.5 Execution summary and error messages

Every operation returns a summary (`requests`, `records`, `bytes`, `elapsed_ms`, `complete`) that
feeds the SQL Dev `execution_log` ("4 GET requests, 2,380 records, 1.9 s") and error messages.

The connection test of a saved data source returns the precise reason ("HTTP 401 — the API refused
these credentials", "TLS certificate verification failed for …"). The ad hoc test (unsaved
configuration) returns a generic message, except when the host guard refuses the host — the same
policy as for SQL sources. A response body never appears in a message or a log.

---

## 6. REST: discovery and schema inference

### 6.1 Declaring endpoints

- **Manually**: a form with the `ApiEndpoint` fields and a **"Try"** button (§11) that shows the
  raw first page (truncated), the inferred columns, the detected records path and pagination
  hints. Nothing is saved until the user confirms.
- **OpenAPI 3 import** (URL or JSON/YAML file): each `GET` without path parameters whose response
  is an array, or an object containing an array, becomes a **proposed** endpoint
  (`source=openapi`). The user ticks what to keep. Details:
  - local `$ref`s are resolved; external references are never followed;
  - `allOf` is merged; the first branch of `oneOf`/`anyOf` is used;
  - response `200`, then `2XX`, then `default`;
  - the records path is searched at the first level, then the second (`meta.items`);
  - pagination is guessed from names, in this order: cursor (parameter **and** response field),
    declared `Link` header, next-URL field, offset/limit, page number. A cursor parameter without a
    matching response field proposes nothing and says so (`note`);
  - Swagger 2 is refused. YAML anchors and aliases are refused (`_NoAliasLoader`), to avoid the
    YAML equivalent of an entity-expansion bomb;
  - **server prefix**: when `servers[0]` goes deeper than `base_url`'s path (`/v1/shop` vs
    `/v1`), the difference is prepended to every proposed path; if they diverge otherwise, a
    warning says so;
  - GETs with path parameters and GETs that do not return a list are reported as skipped.
- **Remote spec document**: a relative URL, or one on the API's origin, is fetched **with** the
  data source's authentication (a spec is often served by the API itself). A URL elsewhere is
  fetched **without** authentication, so the API's credentials never go to another host — but
  still through the protected client (same SSRF check and address pinning).

The OpenAPI spec **is only used to propose endpoints**. Column types always come from the real
sample (§6.2): a spec often lags behind the API it documents, and it keeps a single inference
logic.

### 6.2 Schema inference

At introspection, the endpoint is read up to `INTROSPECTION_SAMPLE_RECORDS` records, which are
flattened (§7) to derive the columns:

| Observed values | `DsColumn.data_type` |
|---|---|
| integers only | `bigint` |
| numbers, at least one decimal | `decimal` |
| booleans | `boolean` |
| strings, all ISO 8601 dates | `date` |
| strings, all ISO 8601 date-times | `timestamp` |
| dates and date-times mixed | `timestamp` (lossless widening) |
| other strings, or mixed types | `varchar` |
| a field sometimes an object, sometimes a scalar | `json` |
| object beyond the maximum depth, or array of scalars | `json` |
| array always empty in the sample | `json` (nothing says what it contains) |
| always `null` in the sample | `varchar`, `is_nullable=True` |

A record that is not an object becomes a single `value` column. `is_nullable` is `True` as soon as
a record lacks the field or has it `null`. Fields in `primary_key` get `is_primary_key=True`.

**Sample limit.** A field absent from the sample is absent from the catalog. On re-introspection,
a field that disappeared from the sample **is not deleted**: absence from 500 records does not
prove absence from the API (sparse fields). Only new fields are added, and semantic fields are
never touched — the idempotence rule of [`CATALOG_APP.md`](./CATALOG_APP.md). OData does not have
this limit (§6.3.2).

### 6.3 OData

#### 6.3.1 Discovery through `$metadata`

"Discover" reads `$metadata` (EDMX, XML), parsed with **`defusedxml`** (`api/odata.py`): an XML
document from a third party can never trigger an external entity (XXE) or an entity-expansion
bomb. Each `EntitySet` becomes a **proposed** endpoint (`source=odata_metadata`). Dataverse exposes
thousands of them, so the discovery dialog is filterable and nothing is created unless ticked.

The connection test also reads `$metadata` to detect `odata_version`. Detection uses a regular
expression on the first 8 KB of the document (`Edmx Version`, then `DataServiceVersion`): only two
attributes are needed and a regex expands no entity. `4.0` → v4; `1.0` with
`DataServiceVersion` 2.0 → v2; v3 is refused.

#### 6.3.2 The schema is declared, not inferred

For OData, introspection **reads no data**: it translates the `EntityType` into columns.

| EDM type | `data_type` |
|---|---|
| `Edm.String` | `varchar` |
| `Edm.Guid` | `uuid` |
| `Edm.Int16/32/64`, `Edm.Byte`, `Edm.SByte` | `bigint` |
| `Edm.Decimal`, `Edm.Double`, `Edm.Single` | `decimal` |
| `Edm.Boolean` | `boolean` |
| `Edm.Date` | `date` |
| `Edm.DateTimeOffset`, `Edm.DateTime` (v2) | `timestamp` |
| `Edm.TimeOfDay`, `Edm.Time` (v2) | `time` |
| `Edm.Binary`, `Edm.Stream`, spatial types | skipped (no column) |
| `ComplexType` | flattened columns `address__city` (§7), same depth limit as REST |
| `Collection(ComplexType)` | child table (§7) |
| `Collection(Edm.*)` | `json` |

- The parser handles namespace aliases and inheritance (`BaseType`, inherited key).
- `Nullable="false"` → `is_nullable=False`; `<Key>` → `is_primary_key` and
  `ApiEndpoint.primary_key`. The entity type and key are rewritten on the `ApiEndpoint` at each
  introspection: they come from the service, not from user input.
- **`NavigationProperty` with `ReferentialConstraint`** (v4) and constrained `Association`s (v2)
  become `TableRelation`s (`source=generated`), like a SQL database's foreign keys, **only if each
  entity type maps to exactly one catalogued table** — otherwise the target would be a guess. A
  navigation without a declared constraint creates nothing; the Relationship Interpreter then
  handles it as it does for a SQL database without FKs.
- `odata.table_schema` produces the same `TableSchema` as REST's `infer_schema` (same names, same
  technical columns), so preview and profiling do not distinguish REST from OData.

Consequence: at the `metadata_only` exposure level, an OData source is **as strict as a SQL
database**, since introspection reads no values (§8).

#### 6.3.3 Reading

Pages are read with the endpoint's `query_params` (which may contain `$filter` and `$select`), and
server-driven paging is followed. `$expand` is not used.

OData v2 values are normalized before loading into DuckDB: `/Date(ms)/` becomes a UTC timestamp,
`PT13H20M5S` durations become times, and `Edm.Int64` / `Edm.Decimal` sent as strings become
numbers.

#### 6.3.4 Two known targets

- **SAP B1 Service Layer**: OData v4, `session_login`, often on-premise (hence in
  `DATASOURCES_ALLOWED_PRIVATE_HOSTS`) with an internal CA (`ca_certificate`). Pages of 20 by
  default, raised via `Prefer: odata.maxpagesize` in `default_headers`.
- **Dynamics 365 / Dataverse**: OData v4, `oauth2_client_credentials` with Entra ID
  (`scope = https://<org>.crm.dynamics.com/.default`).

**Limit with `origin_systems`.** Origin-system references describe a system's SQL tables (`OCRD`,
`ORDR` for SAP B1). Service Layer entity sets have other names (`BusinessPartners`, `Orders`), so
importing a reference finds no name match. Linking an OData source to an `origin_system` is
possible but of limited value.

---

## 7. Flattening: from JSON to relational tables

One module, `api/flatten.py`, is used **identically** by REST introspection, profiling and the
preview: `infer_schema` (introspection) and `extract_rows` (preview and profiling). If introspection
and preview flattened differently, the catalog would describe columns the preview does not produce.

### 7.1 Rules

1. **An endpoint yields one root table** `group.name`.
2. **A nested object yields flattened columns**, with `__` as separator:
   `{"customer": {"address": {"city": "Lyon"}}}` → `customer__address__city`.
3. **An array of objects yields a child table** `group.name__field` (`sales.orders__lines`),
   recursively. An array of scalars stays a `json` column.
4. **Maximum depth: 3.** Beyond it, the object or array stays a `json` column.
5. **Names** are converted to snake_case, restricted to `[a-z0-9_]` and truncated to 63
   characters. A collision or an over-long name gets a hash suffix of the path, stable from one
   introspection to the next. A normalized name never starts with `_`, so technical columns keep
   their exact names.
6. **Each column keeps its original JSON path** in `ApiTableBinding.layout`. The preview reads
   values through this layout and **never recomputes a name**, so a new sample — even a different
   one — yields exactly the columns the catalog describes. Paths are lists of keys, not dotted
   strings, because a JSON key can contain a dot (`@odata.etag`).

### 7.2 Technical columns

| Column | Where | Value |
|---|---|---|
| `_row_key` | every table | Root: the serialized primary key if `primary_key` is set, otherwise a SHA-1 hash (16 characters) of the canonical record — same record, same key at every read; `is_primary_key=True` when no business key exists. Child: `<parent key>/<index>` (a hash would give the same key to two identical rows of one parent) |
| `_parent_row_key` | child tables | `_row_key` of the parent record |
| `_list_idx` | child tables | position in the original array |

The child → parent relation is created as a `TableRelation` (`_parent_row_key` → `_row_key`,
`many_to_one`, `source=generated`). The Relationship Interpreter and the Schema Narrator see it as
any foreign key.

### 7.3 Introspection (`api/introspection.py`)

`list_endpoints`, `introspect` and `write_catalog` implement `list_objects` / `introspect` for API
connectors. Re-introspection only updates structure (types, keys, nullability, layout):

- semantic fields are never touched;
- no column is deleted;
- layouts are **merged**, so a field seen in a previous sample keeps its path and becomes readable
  again as soon as it reappears;
- a table name claimed by two endpoints (the child `orders__lines` of `orders` and an endpoint
  named `orders__lines`) is refused with a message naming both.

The introspection picker in `catalog/views.py` deletes unticked tables. Because it lists endpoints
only, an API table counts as ticked when its endpoint is (`_endpoint_key`); child tables — and the
documentation written on them — therefore survive re-introspection.

---

## 8. Profiling and LLM exposure (`api/profiling.py`)

`ApiConnector.profile_table` reads up to `PROFILING_SAMPLE_RECORDS` records from the endpoint,
flattens them, loads them into the **same DuckDB sandbox as the preview** (§9.2) and computes **the
same statistics, stored in the same shape** as `catalog/profiling.py` (`null_count`,
`distinct_count`, `min`/`max` except for `json`/`boolean`/`uuid`, `distinct_values` below
`DISTINCT_VALUES_THRESHOLD`, `sample_rows`). The exposure policy is applied by **the same code**:
`catalog/data_exposure.policy_for_table`.

`DsTable.row_count` is:

- exact if the sample is complete;
- otherwise `/$count` (OData, with the endpoint's `$filter`) or `total_path` (REST);
- unknown (`null`) for an incomplete child table — its full size cannot be known without reading
  every parent.

Two differences from SQL, made visible rather than hidden:

- **Statistics describe a sample.** `profiling_data.sample_basis = {"records": N, "complete":
  bool}`. The table page shows it, and the Schema Narrator (`catalog/narration.py`) is told in its
  prompt ("column statistics below were computed on a sample of N records") so it does not present
  a partial `distinct_count` as a fact about the whole table. `_is_fully_null` compares
  `null_count` with the sample size, not the total row count.
- **`metadata_only` and REST.** For a SQL database, `metadata_only` means SourceIQ **reads no
  values** ([`DATA_FLOW.md`](./DATA_FLOW.md)). A schemaless REST API must be sampled to learn the
  shape of its data (§6.2). Those values are read in memory, discarded, never stored or sent to an
  LLM — **but they are read**. OData has no such caveat (§6.3.2). At `metadata_only`, profiling an
  API source reads nothing, as for SQL — not even to count nulls; only the OData `/$count` is
  requested, since it is a number, not a value.

No other agent changes: their prompts contain names, types and keys only, and an API-derived table
has them like any other.

---

## 9. Execution: the ephemeral preview

### 9.1 A `run_read_only_query` on an API source

1. **`validate_read_only_select(sql)`**, the same function as for SQL (a single `SELECT` or
   `WITH`, no DML or DDL). For the DuckDB connector only (`Connector.extra_disallowed_keywords`),
   the DuckDB-specific keywords `ATTACH`, `DETACH`, `COPY`, `INSTALL`, `LOAD`, `PRAGMA`, `EXPORT`,
   `IMPORT`, `SET`, `RESET`, `CHECKPOINT` are refused before DuckDB is even opened. They are not
   added to the shared list, where they would protect nothing and could reject legitimate SQL
   queries; the sandbox remains the real guard.
2. **Tables needed.** Every `DsTable` of the data source whose name appears as a word in the SQL
   is selected. This is deliberately a **superset**: loading one table too many costs an HTTP call;
   missing one produces an incomprehensible error. If no known table appears, the preview fails
   with "no table of this source is referenced". A referenced table whose endpoint is disabled
   (`is_active=False`) makes the preview fail with "The endpoint '…' is disabled."
3. **Fetch.** The endpoints involved are grouped (a child table costs no extra call: it comes from
   its root's response) and read up to `PREVIEW_SAMPLE_RECORDS` each.
4. **Load.** A fresh **in-memory** DuckDB connection receives one table per `DsTable` involved,
   created with the catalog schema (same names, `DsColumn` types). A field present in the data but
   absent from the catalog is ignored; a catalog column absent from the data is `NULL`. The SQL
   therefore sees **exactly** what the catalog describes.
   - Data goes in as a **single JSON parameter** read by `from_json` (about 0.3 s for 10,000 rows,
     far faster than row-by-row parameters or per-column lists). Columns are addressed by position
     (`c0`, `c1`…), so no name ever goes into the struct string.
   - The reader is tolerant: a value that does not match its column's type becomes `NULL`. These
     are counted and reported in `source_sample.tables[…].values_dropped`, so an unexpected `NULL`
     has an explanation.
   - Type mapping: `decimal` → `DOUBLE` (JSON numbers are already floats); `json` and `uuid` →
     `VARCHAR` (the JSON text); timestamps with an ISO offset (`+02:00`) are converted to UTC in
     Python first, because DuckDB would ignore the offset; `NaN`/`Infinity` are read as `null`
     during parsing, because DuckDB's JSON reader rejects them.
5. **Execute**, with the same return contract as SQL: cursor read up to `row_limit + 1`,
   `truncated`, then `_json_safe`.
6. **Close.** The connection is closed and the records released. Nothing touches the disk.

The result adds a key to `preview_sample`:

```json
"source_sample": {"tables": {"sales.orders": {"records": 10000, "complete": false, "values_dropped": 0}}, "requests": 12, "elapsed_ms": 4210}
```

### 9.2 The DuckDB sandbox (`api/sandbox.py`)

DuckDB can read files and URLs from SQL (`read_csv('/etc/passwd')`, `read_json('https://…')`),
install extensions and attach databases. On a server that is a hole, not a feature. Every
connection is opened already locked down — the settings are part of
`duckdb.connect(":memory:", config=…)`, never statements run afterwards:

```python
SANDBOX_CONFIG = {
    "enable_external_access": False,       # no files, URLs or extensions
    "autoinstall_known_extensions": False,
    "autoload_known_extensions": False,
    "memory_limit": "512MB",
    "threads": 2,
    "temp_directory": "",                  # no spilling to disk: a query that doesn't fit fails
    "lock_configuration": True,            # the query cannot re-enable anything
}
```

Loading (step 4) goes through DuckDB's Python API with a bound parameter, never a file read, so it
works with external access off. On such a connection, `read_csv`, `read_json` (file and URL),
`glob`, `ATTACH`, `INSTALL`, `LOAD`, `COPY` and `SET` all fail.

**Timeout.** DuckDB has no `statement_timeout`. The query runs in a thread, and
`connection.interrupt()` is called when it exceeds the budget. The `PREVIEW_TIMEOUT_SECONDS` (30 s)
budget covers **HTTP fetching and the query together** (via `ApiClient(budget_seconds=…)`): a slow
API eats into the query's time. The error says which stage ran out.

`duckdb` is imported lazily in the connector method, so `connectors` stays importable even where
DuckDB is missing; only API previews would fail.

### 9.3 The visible limit: a sampled preview

For a SQL database, the preview runs the query on the whole table. For an API, it runs on **the
first N records**. A `WHERE`, a `GROUP BY` or a `COUNT(*)` therefore applies to the sample, not the
whole dataset. This is the direct consequence of the ephemeral design, and it is made **visible**:

- `ResultGrid` (shared by the query worksheet and the quick preview) shows a banner above the
  results when `source_sample` reports a partially read table or values dropped by their column
  type. Nothing is shown for a SQL database or a complete API read;
- an OData `$filter` or fixed `query_params` on the endpoint target the sample (for example, last
  month's orders) when the query under development needs it.

### 9.4 Quick preview ("Select top 100 rows")

`build_select_top_n` returns `SELECT * FROM "group"."name" LIMIT n`. The connector recognizes that
exact query and requests only N records (`$top = N + 1` for OData) instead of the full sample. The
endpoint `POST /api/v1/tables/{id}/quick-preview/` is the same as for SQL sources.

### 9.5 What benefits without changes

Agents Studio (Execute Query) and the autonomous agents call `run_read_only_query`: they work on an
API source with the same guards.

---

## 10. SQL Dev

### 10.1 Dialect

`Connector.dialect` is the source of the dialect everywhere SQL Dev reads it:

- `sqldev/agent.py` (chat prompt);
- `QueryExecSerializer.dialect_code` / `dialect_name`;
- the documentation collector (`documentation/collectors/sqldev.py`), so an export names the
  dialect of a DuckDB query correctly.

For SQL sources the labels are `db_type.name`. For an API source the code is `duckdb` and the label
"DuckDB (flattened API data)".

### 10.2 Prompt

For an API source (dialect `duckdb`), the SQL Dev chat prompt receives an extra block of facts just
below the dialect line — **stated**, not inferred:

- tables are API resources flattened as in §7;
- a child table joins its parent on `child._parent_row_key = parent._row_key`;
- `json` columns hold raw JSON: avoid them in joins and filters;
- the query runs on DuckDB over a **sample** of the API's records, so a preview `COUNT(*)` is not a
  total;
- prefer standard SQL (`CAST`, `COALESCE`, `CASE`, `EXTRACT`) to DuckDB-only syntax (`::`,
  `strftime`, `list_*`, `GROUP BY ALL`), so the query stays portable.

The prompt for a SQL source is unchanged. Identifier validation (`sqldev/identifiers.py`) and
relevant tables work as-is: they only read `DsTable`.

### 10.3 Frontend

`frontend/lib/sql/dialects.ts` has a `duckdb` entry: CodeMirror uses the `PostgreSQL` mode (DuckDB
follows its syntax and quoting) and `sql-formatter` uses its `duckdb` grammar. SQL Studio (object
tree, double-click, context menu) is unchanged: it reads `useTables` / `useTable`.

---

## 11. REST API

All routes are under `/api/v1/`. The existing data source endpoints accept a nested
`api_connection` body for `kind=api`. Discovery modules (`api/discovery.py`, which loads
`defusedxml` and `PyYAML`) are imported inside the actions, not at startup.

| Method and route | Effect | Permission (`DATASOURCES`) |
|---|---|---|
| `POST projects/{id}/datasources/` · `PATCH datasources/{id}/` | create and update, nested `api_connection`; secret `write_only` | **manage** to create or to change the connection; edit for the rest (§12) |
| `POST datasources/test-connection/` (ad hoc) · `POST datasources/{id}/test-connection/` | REST: `GET base_url + health_path`; OData: `GET $metadata` and version detection | run |
| `GET` · `POST datasources/{id}/endpoints/` | list (not paginated — an OData service easily exceeds one page) and create `ApiEndpoint`s | view · edit |
| `GET` · `PATCH` · `DELETE api-endpoints/{id}/` | detail, update, delete. Deleting does **not** remove the `DsTable`s (§3.4) | view · edit |
| `POST datasources/{id}/endpoints/try/` | tries an **unsaved** endpoint configuration (§11.1). Nothing is persisted | run |
| `POST datasources/{id}/discover/` | OData: reads `$metadata`; REST: imports an OpenAPI spec (`{"url": …}` or file). Returns endpoint **proposals** without creating anything | run |
| `POST datasources/{id}/endpoints/bulk-create/` | creates the ticked proposals (§11.2) | edit |

Discover and Try share the `connection_test` rate limit: a spec URL is one more host chosen by the
caller.

**Unchanged**, because they go through the connector: `schema-preview`, `introspect`, `profile`,
`quick-preview`, and every `query-execs` action.

The `try` response contains real API values. It goes to the user's screen, never to an LLM — the
same status as a SQL preview result ([`DATA_FLOW.md`](./DATA_FLOW.md)).

### 11.1 Try

The configuration goes through the endpoint serializer in `dry_run` mode, without the uniqueness
check or rename lock (one often tries the existing endpoint being edited). The response contains:

- the first 20 records;
- the raw first page (at most 20,000 characters);
- the tables and columns that would result;
- the **detected** records path when the response is an object and none was set (the most common
  mistake on first entry);
- pagination hints when the configuration follows none (`Link` header, `next` field, cursor field).

A failed call answers `200` with `ok: false` and the reason, like the connection test of a saved
data source.

### 11.2 Discover and bulk create

`discover` creates nothing. Proposed names reuse the name of an existing endpoint on the same path
(`already_exists` flags it); others are normalized with the column rules (§7.1), with a hash suffix
on collision. For OData, the group is the normalized `EntityContainer` name.

`bulk-create` passes each proposal through the same serializer as a manually entered endpoint
(`ApiEndpointProposalSerializer`), plus the only two fields discovery may set: `source` and
`odata_entity_type` (refused outside OData). A proposal therefore cannot introduce a configuration a
human could not have typed. Creation is all-or-nothing: one refused proposal creates none, and
refusals are listed by position.

---

## 12. Permissions

No new module or verb: everything lives under `Module.DATASOURCES`, where the user meets it (see
[`ROLES_AND_PERMISSIONS.md`](./ROLES_AND_PERMISSIONS.md)). **edit** describes the source
(endpoints, pagination), **run** contacts it (test, discover, try), **manage** touches the
connection.

The connection rule applies to **both** a database password and an API secret:

- **`manage`** to **create** a data source and to **change its connection**. Besides the secret,
  this covers host, port, database, schema, user and type for a database; URL, authentication,
  headers, CA and health path for an API. The address matters as much as the secret: changing it
  while keeping the stored secret would send that secret to the new host at the next connection
  test.
- **`edit`** for everything else: name, description, AI data exposure. A connection value sent back
  **unchanged** by the form does not count as a change (`touches_connection`, which normalizes
  blanks, numbers and a trailing URL slash the way the serializer does).
- Implementation: `ProjectDataSourcesViewSet.required_write_action = MANAGE` for creation; on
  `DataSourceViewSet`, a `required_action` property returns `MANAGE` when a PATCH/PUT touches the
  connection. Refusal therefore goes through the existing permission class, with its `authz.denied`
  audit event.
- Testing a saved data source and managing an API's endpoints do not change verb: they replace no
  secret. Deleting a data source requires `edit`.

---

## 13. Frontend

Screens live under `frontend/app/(app)/orgs/[orgSlug]/projects/[projectId]/datasources/`; see
[`frontend/FRONTEND_SCREENS.md`](./frontend/FRONTEND_SCREENS.md).

- **Data source drawer** (`datasource-drawer.tsx`): the "New datasource" drawer offers the API
  types under an *APIs* heading. For an API type, `api-connection-fields.tsx` replaces host, port,
  database and user:
  - only the parameters of the chosen authentication type are sent, so switching types leaves no
    leftovers;
  - the secret is never pre-filled, and an empty secret keeps the stored one;
  - headers are entered as `Name: value` lines;
  - the type cannot be changed when editing;
  - the ad hoc test sends `api_connection` and asks to re-enter the secret, as for a password.

  "New datasource" is only shown with `manage`. Without `manage`, the edit drawer replaces the type,
  connection and test controls with a sentence explaining why, and sends only the name, the
  (unchanged) type and the AI exposure.
- **Endpoints panel** (`endpoints-panel.tsx`), a side panel opened from the data source's row in
  the list. It gathers the endpoint list, discovery (`$metadata`, or OpenAPI by URL or file —
  proposals filterable and tickable, already-added ones disabled) and the endpoint form
  (`endpoint-form.tsx`) with **Try**. Try shows the tables and columns that would result, the raw
  page, the pagination hints and the detected records path with a *Use it* button. Name and group
  are locked once the endpoint has catalogued tables — the same lock as the server.
- **Catalog**: tables carry an `api_source` field (endpoint, path, JSON path, parent table) in the
  list and detail serializers (with a `select_related` to avoid one query per row). The tree marks
  a child table with `↳`. A table's header says which API endpoint it comes from ("From the API
  endpoint /users") and shows a "sampled · N records" badge when its statistics come from an
  incomplete sample.
- **SQL Dev**: the dialect label comes from the serializer; `ResultGrid` shows the sample banner of
  §9.3.

---

## 14. Worked example — SAP B1 Service Layer

1. A project adds an **OData** data source: URL `https://sap-b1.client.local:50000/b1s/v1`,
   `session_login` authentication (company database, user, password), internal CA pasted into
   `ca_certificate`. The operator has added the host to `DATASOURCES_ALLOWED_PRIVATE_HOSTS`.
   "Test connection" succeeds and detects OData v4.
2. **Discover** reads `$metadata` and proposes ~600 entity sets. The user filters and ticks
   `BusinessPartners`, `Orders`, `Items`.
3. **Introspection** (no data read): `b1.orders` with typed columns, key `DocEntry`;
   `b1.orders__document_lines` (from `Collection(DocumentLine)`), linked by `_parent_row_key`;
   the relation `Orders.CardCode → BusinessPartners.CardCode` comes from a declared constraint.
4. **Profiling**, with the data source at `no_sample_rows`: 5,000 orders read, statistics marked
   as sampled, no sample rows kept.
5. The Schema Narrator documents the tables and the Relationship Interpreter qualifies the
   relations, seeing them as ordinary SQL tables.
6. **SQL Dev**: "order lines with customer and item, since 2025". The agent writes DuckDB SQL that
   joins `orders__document_lines` to `orders` on `_parent_row_key`. Preview: 10,000 orders read and
   812 rows returned, with the sample banner. The user adds `$filter=DocDate ge 2025-01-01` to the
   endpoint and re-runs: the sample is now targeted.
7. **Mark as final**: the query joins the project's lineage (tables `b1.orders` and
   `b1.orders__document_lines`) and the `sql_queries` block of the documentation.

---

## 15. Code map

| Component | Location |
|---|---|
| Models | `apps/datasources/models.py` (`DBType.kind`, `ApiConnection`, `ApiEndpoint`, `ApiTableBinding`) |
| Configuration validation | `apps/datasources/api/config.py` |
| Caps | `apps/datasources/api/limits.py` |
| HTTP client, SSRF, auth | `apps/datasources/api/http.py` (`ApiClient`, `_PinnedAdapter`, `resolve_allowed`) |
| Pagination and record extraction | `apps/datasources/api/fetch.py` (`fetch_records`) |
| Flattening | `apps/datasources/api/flatten.py` (`infer_schema`, `extract_rows`) |
| DuckDB sandbox | `apps/datasources/api/sandbox.py` |
| OData `$metadata` | `apps/datasources/api/odata.py` |
| Introspection | `apps/datasources/api/introspection.py` |
| Profiling | `apps/datasources/api/profiling.py` |
| Discovery, Try | `apps/datasources/api/discovery.py` (`discover_odata`, `discover_openapi`, `load_spec`, `fetch_spec`, `try_endpoint`, `detect_records_path`) |
| Connectors | `apps/datasources/connectors/` (`api.py`: `RestApiConnector`, `ODataConnector`) |
| Views | `apps/datasources/views.py` (`DataSourceApiEndpointsViewSet` with `discover`, `try_endpoint`, `bulk_create`) |
| Dependencies | `duckdb`, `defusedxml`, `PyYAML` in `backend/requirements.txt` |
| Tests | `apps/datasources/test_api_datasources.py`, `test_api_http.py`, `test_api_preview.py`, `test_api_introspection.py`, `test_api_discovery.py`; `apps/sqldev/tests.py` (`ApiDatasourceSqlDevTests`); frontend `datasource-drawer.test.tsx`, `endpoints-panel.test.tsx`, `catalog-tree.test.tsx`, `result-grid.test.tsx`, `lib/sql/dialects.test.ts` |

---

## Not yet implemented

- **GraphQL, SOAP, XML/CSV responses on REST.** GraphQL would require `POST`s, which are reserved
  for authentication.
- **`POST` search endpoints.**
- **Endpoints with path parameters** (`/customers/{id}/orders`), which would require iterating over
  another resource.
- **OData `$expand`**, to bring related entities back in one call.
- **Pushing filters down to the API**: translating a preview's `WHERE` into `$filter` so the sample
  is the right one. Meanwhile, the endpoint's `query_params` do it by hand.
- **Persistent snapshot** of API data (excluded by the ephemeral design; would need a short
  lifetime and a purge tied to `llm_data_exposure`).
- **OAuth token cache**, **delegated OAuth flows** (authorization code), **rate limiting
  coordinated across workers**.
- **Cross-origin redirects** (redirects are same-origin only).
- **Mapping between OData entity sets and reference SQL tables** for `origin_systems` (§6.3.4).
- **Removing vanished fields** on REST re-introspection (§6.2).
