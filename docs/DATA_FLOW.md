# Data flow — what leaves the platform, to whom, and where

> **Purpose.** Answer precisely the question every client security review asks: *"an AI reads our
> database — what leaves, to whom, in which region, and how long do you keep it?"*
>
> This document describes **the actual behaviour of the code**, not an intention. Every statement
> points to the file that produces it, so it can be checked by someone who does not trust it. Known
> limitations are listed in §8.
>
> Companion documents: [`SECURITY_REVIEW.md`](./SECURITY_REVIEW.md) (risk analysis) and
> [`DATASOURCE_DOC_AGENTS.md`](./DATASOURCE_DOC_AGENTS.md) (what the documentation agents do). Paths
> below are relative to `backend/`.

---

## 1. The three boundaries

| # | Boundary | Direction | Content |
|---|---|---|---|
| 1 | **The client's database or API** | The platform connects to it, read-only (for an API: `GET` requests, plus the authentication `POST`) | Schema metadata, statistics, quality-check counts, and — depending on §4 — a few sample rows and values |
| 2 | **The LLM provider** | The platform sends | Prompts. This is the only boundary where data leaves the perimeter for a third party |
| 3 | **User-provided URLs** | The platform fetches | A web page the user designates as source documentation, or an HTTP call configured in an agent |

**There is no other outbound traffic**: no telemetry, no third-party analytics, no external CDN, no
error-tracking service. Web fonts are bundled into the frontend at build time. Boundary 2 is the one
that matters, and §4 puts it under the client's control.

### What is read from the source (boundary 1)

| Operation | Code | Reads |
|---|---|---|
| Introspection | `apps/catalog/introspection.py` | Schemas, tables, columns, types, keys, constraints |
| Profiling | `apps/catalog/profiling.py` | Row counts, null/distinct counts, min/max, distinct values, 10 sample rows per table — values only when §4 allows |
| Quality rules and referential-integrity checks | `apps/catalog/quality_checks.py` | One `COUNT` query per rule or relation (`not_null`, `unique`, `accepted_values`, `range`, `regex`, `like`, `row_count_min`, `custom_sql`, orphaned foreign keys), plus — only when §4 allows reading values — up to 5 violating values |
| Routine scan | `apps/sqldev/routines.py` | Definitions of views, procedures and functions |
| SQL preview | `apps/sqldev/preview.py` | The user's own `SELECT`, capped at 1 000 rows and 30 s |

Every query that is not introspection goes through `Connector.run_read_only_query`
(`apps/datasources/connectors/base.py`), guarded by `validate_read_only_select`
(`apps/datasources/connectors/readonly.py`): a single statement, `SELECT`/`WITH` only, a row cap and
a statement timeout. On PostgreSQL the session itself is read-only
(`apps/datasources/connectors/sql.py`). Quality checks are **read-only and time-bounded** (60 s per
check); identifiers come from the catalogue and are quoted by the dialect, user-supplied literals are
validated and escaped; nothing in `quality_checks.py` opens its own connection.

---

## 2. What is sent to an LLM provider, feature by feature

Established by reading each prompt builder, not by assumption.

| Feature | What the prompt contains | Are database **values** included? |
|---|---|---|
| **Schema Narrator** (`apps/catalog/narration.py`) | Schema/table/column names, types, nullability, keys, row count, `null_count`, `distinct_count`, detected relations, relevant insights from client-provided documentation — **plus, depending on §4**: up to 5 sample rows, distinct values, min/max | **Yes — the only one.** Controlled by §4 |
| **Relationship Interpreter** (`apps/catalog/relationship_interpreter.py`) | Table and column names, existing descriptions, detected relation type, join rules from client-provided documentation | No, at any level |
| **SQL Intelligence agent** (`apps/sqldev/agent.py`) | Table/column names, dialect, the user's request, the generated SQL, and the error message of the last failed preview | No rows. **Preview results are never sent back to the model** — execution is local, capped at 1 000 rows, and stops there. A failed preview's error text is sent, and can quote a value (§8) |
| **Lineage Mapper** (`apps/kpis/lineage_mapper.py`) | KPI definitions, column names, documentation insights | No |
| **KPI Extractor** (`apps/kpis/kpi_extractor.py`) | **The full text of documents the user uploaded** | No database data; document content, yes — that is the feature |
| **Document Analyst** (`apps/knowledge/analyst.py`) | **The text of sections of client-provided documents** | Same: documentation provided on purpose, analysed on request |
| **Image transcription** (`apps/knowledge/transcription.py`) | **An uploaded image** (e.g. an ERD screenshot), downscaled, sent to a vision model | Whatever the image shows |
| **Agents Studio assistance** (`apps/agents_studio/config_suggester.py`, `apps/agents_runtime/planner.py`) | Node configuration, the user's objective, the tool menu | No |
| **Custom and autonomous agents** (`apps/agents_runtime/`) | Prompts written by the user, catalog metadata, document text, HTTP tool responses the workflow wires in | See below |

Two kinds of data, not to be confused in an answer to a client:

- **Database data** — records about people, orders, amounts. Only the Schema Narrator can see it in
  its prompt, and §4 gives the client control over it.
- **Client-provided documentation** — a data dictionary, a functional spec. The user uploads it *to
  be read*; analysing it is the feature. It leaves as soon as a document is added, and §4 does not
  cover it. Not uploading a document is the only way not to send it.

**Agents.** The prompts of Agents Studio workflows are written by the user, so their content is what
the user puts in them (§8). Query results produced by an `execute_query` step are stored and shown to
the user; the autonomous agent's reasoning loop (`apps/agents_runtime/reasoning.py`) only receives
the **row count and column names** of a query result, not its rows — but when a query **fails**, the
driver's error text is passed back to the model so it can correct itself, and a crafted query can make
that error quote a value ([`SECURITY_REVIEW.md`](./SECURITY_REVIEW.md) S-34, §8). Agent queries go
through the same `run_read_only_query` guard as everything else.

---

## 3. What never leaves

| Item | Guarantee |
|---|---|
| Database passwords, API keys, service-principal secrets | Encrypted at rest (Fernet), `write_only` in the API — never returned by the API, never placed in a prompt |
| Results of an SQL preview or an agent query | Execution is local and read-only; result rows go to the user's screen, never to the model. The exception is the **error text of a failed query**, which the SQL Intelligence agent and autonomous agents send back to the model and which a crafted query can make quote a value (§8) |
| Binary content of uploaded files | Only the extracted text is used; the file itself does not leave the platform (images are the exception — see §8) |
| Identity of platform users | No name, email or account identifier is included in a prompt |

---

## 4. The switch: three levels, chosen per datasource

`DataSource.llm_data_exposure` — set **per connection**, because a demo database and a production
database do not call for the same answer. Changing it is a datasource edit (`datasources: edit`, see
[`ROLES_AND_PERMISSIONS.md`](./ROLES_AND_PERMISSIONS.md)).

| Level | Sample rows in prompts | Distinct values, min/max in prompts | What is **read** from the client's database |
|---|---|---|---|
| `full` (default) | 5 full rows | Yes | All profiling |
| `no_sample_rows` | **None** | Yes | All profiling |
| `metadata_only` | **None** | **None** | **No value is read at all** |

**What each level means, in review language:**

- `full` — "real records may be seen by the model provider". Best documentation quality: the agent
  sees what a column really contains.
- `no_sample_rows` — "no row leaves, but aggregate values do": the 20 distinct values of a status
  column, the extreme dates of a date column. **A value domain is not a record about a person** —
  this level keeps most of the quality while removing most of the risk.
- `metadata_only` — "no value of any kind". Names, types, keys, counts. At this level the platform
  does not merely stop sending: **it stops reading** (profiling no longer issues the sample query or
  the distinct-values query, quality checks no longer fetch violating values), and **it purges** what
  it had already stored when the switch happens (`purge_stored_values`, called from
  `apps/datasources/serializers.py`).

**Three properties that make the setting enforceable:**

1. **A single enforcement point.** `apps/catalog/data_exposure.py` (`Policy`) filters the *data
   structures*, not the prompt text. Prompt builders only get what the policy let through: there is
   no string a future developer could forget to filter.
2. **The tests assert on the prompt actually built**, not on the filtering function: recognisable
   values are planted in the data and their absence from the final prompt is checked
   (`DataExposureTests`, `apps/catalog/tests.py`).
3. **The switch is retroactive.** Moving to `metadata_only` also answers the second question of a
   review — not "what do you send" but "what do you still hold".

**API sources (REST, OData).** An API is a datasource like any other for this setting: the same
`llm_data_exposure`, enforced by the same `data_exposure.py` on the same structures (see
[`API_DATASOURCES.md`](./API_DATASOURCES.md)). Three differences:

- **REST at `metadata_only`: a sample is still *read* during introspection.** A REST API does not
  declare its schema; to learn the shape of its records the platform reads up to 500 of them, in
  memory, discards them, and neither stores nor sends any (`apps/datasources/api/limits.py`). This is
  weaker than the "no longer reads" promise of a SQL database. **OData has no such caveat**: its
  schema comes from `$metadata`, no data is read.
- **At `metadata_only`, profiling an API reads nothing at all** — not even to count nulls, which a
  database can do without returning a value but an API cannot. Only OData's total record count
  (`/$count`) is requested: a number, not a value.
- **Statistics describe a sample** (up to 5 000 records), and the Schema Narrator prompt says so.

An SQL preview against an API source reads records on the fly, loads them into an **in-memory,
isolated DuckDB database** (no file, URL or extension access, locked configuration, no disk writes),
runs the query and discards everything. As for a SQL database, the result goes to the user's screen,
never to the model (a failed query's error text is the exception, §8).

**Counters kept at every level:** `null_count` and `distinct_count`. A count describes the *shape* of
the data without revealing its content; without them the agent could not tell a status column from an
identifier.

**The default is `full`**, so the choice is explicit in both directions.

---

## 5. Where requests go: providers and regions

The provider is configured **per project** (`LLMProviderConfig`), with the client's own key if they
wish.

| Provider | Endpoint | Region | Who holds the contract |
|---|---|---|---|
| **Anthropic (Claude)** | `api.anthropic.com` | United States | The holder of the configured key |
| **OpenAI** | `api.openai.com` | United States | Same |
| **Azure OpenAI** | **The client's endpoint** (`azure_endpoint`) | **The one the client chose** — France Central, West Europe, etc. | The client, through their existing Microsoft contract |

> **The strongest answer to a European review is the third row.** With Azure OpenAI the client uses
> their own deployment, in their own region, under their own Microsoft contract: prompts do not leave
> their Azure tenant, and the platform is not an additional processor for that part of the flow. See
> [`AZURE_OPENAI.md`](./AZURE_OPENAI.md).

No call is made to an unconfigured provider. There is no vendor "default" provider that takes over.

---

## 6. What the platform keeps, and where

Everything lives in **the deployed instance** — its PostgreSQL database and its file volume. There is
no third-party storage.

| Data | Where | Encrypted | Retention |
|---|---|---|---|
| Catalog metadata (tables, columns, types, relations) | PostgreSQL | No (at rest, beyond host disk encryption) | As long as the datasource exists |
| Sample rows (10 per table) and distinct values | PostgreSQL | No | Until re-introspection, deletion, or switch to `metadata_only` (§4) |
| Quality-check results (counts, up to 5 violating values) | PostgreSQL | No | The last 10 results per rule or relation |
| Client-provided documents (file + extracted text) | Disk volume + PostgreSQL | No | Until deleted by the user |
| Passwords, API keys, secrets | PostgreSQL | **Yes — Fernet** | Until deleted |
| Agent query results | PostgreSQL | No | With the chat session |
| **LLM call log (`LLMCallLog`) — prompt and response in clear text** | PostgreSQL | No | **Unlimited** — see §8 |

The call log is worth raising proactively in a review: by construction it contains a copy of
everything sent to the model. That is what makes traceability possible — and it is also a second copy
of the data, in the same database.

---

## 7. Other outbound flows

- **URL fetching** (`apps/knowledge/fetching.py`) — when a user adds documentation by URL. http/https
  only; any private, loopback, link-local or reserved address refused; **every redirect
  re-validated**; one page, never a crawl.
- **Agents' HTTP tool** (`apps/agents_runtime/http_tool.py`) — same address control, plus an optional
  domain allow-list. What it sends is what the user configured.
- **API datasources** (`apps/datasources/api/http.py`, discovery in `apps/datasources/api/discovery.py`)
  — calls to the API the user connected (OpenAPI / OData `$metadata` discovery, endpoint reads).

These paths and the ad hoc connection test (`apps/datasources/net_guard.py`) share a single
definition of "an address the application refuses to reach" (`config/network.py`).

---

## 8. Known limitations

1. **`LLMCallLog` has no retention policy.** Prompts and responses are kept indefinitely, in clear
   text, in the instance's database.
2. **Custom agents in Agents Studio fall outside the table in §2.** Their prompt is written by the
   user: what they put in it goes to the provider. §4 does not cover them.
3. **TLS is an overlay.** `docker-compose.tls.yml` terminates HTTPS at the proxy with a Let's Encrypt
   certificate, adds HSTS and redirects all plain traffic; it requires a public domain. The base
   `docker-compose.yml` serves plain HTTP for local use. See [`OPERATIONS.md`](./OPERATIONS.md).
   Outbound calls to LLM providers are always HTTPS.
4. **Data at rest is not encrypted at the application level**, except secrets. Protection depends on
   the host's disk encryption.
5. **Indirect prompt injection**: a client-provided document influences the prompts of several
   agents. Safeguards exist (verified verbatim quotation, identifier resolution done in Python after
   the model, an unresolved target capping confidence), but there is no complete mitigation.
6. **Image transcription goes through a vision model**: an uploaded ERD screenshot is sent as-is
   (downscaled) to the configured provider.
7. **A REST API is read in order to be described, even at `metadata_only`** (§4): the introspection
   sample is read in memory and discarded, never stored or sent, but it is read.
8. **A failed query's error text reaches the model.** The SQL Intelligence agent receives the error
   of the last failed preview, and an autonomous agent the error of a failed Execute Query step
   (`apps/agents_runtime/reasoning.py`). Database drivers sometimes quote a value in that message
   (a failed conversion, a constraint), and a deliberately crafted query can force it, even at
   `metadata_only` ([`SECURITY_REVIEW.md`](./SECURITY_REVIEW.md) S-34, accepted).

---

## 9. Check for yourself

| Question | Where to look |
|---|---|
| What actually goes into a prompt? | `apps/llm/models.py::LLMCallLog` — the `prompt` field holds the exact payload, viewable in the application |
| Is the exposure level really enforced? | `apps/catalog/data_exposure.py`, and the `DataExposureTests` that inspect the final prompt |
| To which endpoint? | `apps/llm/client.py` — one client per provider (Anthropic, OpenAI, Azure OpenAI), no other network call |
| What is read from my database? | `apps/catalog/introspection.py` (structure), `apps/catalog/profiling.py` (statistics), `apps/catalog/quality_checks.py` (quality rules and integrity checks) — every query issued is there |
| Can the executed SQL write? | `apps/datasources/connectors/base.py::Connector.run_read_only_query` (guard in `connectors/readonly.py`) — single statement, `SELECT`/`WITH` only, read-only PostgreSQL session, row cap and timeout |
