# SourceIQ — Roadmap

This page lists what SourceIQ does **not** do yet. Everything described in the other documents is built; the
items below are not. They are grouped by area and carry no dates or ordering. Several documents keep a more
detailed "Not yet implemented" section, linked from each area.

Contributions are welcome — see [`../CONTRIBUTING.md`](../CONTRIBUTING.md). If you want to pick up an item,
open an issue first so the design can be discussed.

---

## Accounts, organizations & access

- **Email invitations.** Today a member can only be added if they already have an account. Invitations by
  email, with a token the invitee accepts at sign-up and an optional role profile attached.
- **Email verification and configurable sign-up.** Registration is open and unverified; an option to require
  email verification, or to disable self-registration and rely on invitations only.
- **Password reset.** A "forgot password" flow by email that also revokes the user's existing sessions.
- **MFA, SSO/SAML and SCIM** provisioning, with identity-provider groups mapped onto role profiles.
- **Dedicated approval endpoints.** Some validations (table descriptions, KPIs, insights, relationships) are
  status changes through `PATCH` today; dedicated `approve` actions would gate them on the `approve` verb alone.
- **Finer gating of live reads.** Require `run` (not only `view`) for reads that query a live source, such as the
  schema preview.
- **Organization deletion / offboarding** flow.

Details: [`ROLES_AND_PERMISSIONS.md`](./ROLES_AND_PERMISSIONS.md#not-yet-implemented).

## LLM configuration & usage

- **Organization-level LLM keys.** An LLM provider is configured per project today. A key set once at
  organization level and inherited by its projects (a project key still overriding it), with the effective
  configuration shown in project settings.
- **Optional instance-level key**, read from the environment, for self-hosted deployments that want to provide
  one key to every organization.
- **Optional usage limits per organization** (e.g. monthly token or cost ceilings, number of projects or
  datasources), checked before an LLM call and visible to organization admins. Off by default.
- **Retention and purge policy** for the LLM call log, which currently keeps every prompt and response.
- **Stronger mitigation of indirect prompt injection** coming from client documents and source content.

## Sources & connectors

- **More connectors**: MySQL / MariaDB, Oracle, Snowflake, files (CSV, Excel, Parquet)… Each is a `Connector`
  subclass plus a `DBType` row ([`ARCHITECTURE.md`](./ARCHITECTURE.md) §4).
- **API sources**: GraphQL, SOAP, XML/CSV REST responses and POST search endpoints; path-parameter endpoints
  (`/customers/{id}/orders`); OData `$expand`; pushing SQL `WHERE` clauses down into OData `$filter`; an OAuth
  token cache, delegated OAuth (authorization code) and rate limiting coordinated across workers; cross-origin
  redirects; mapping OData entity sets onto origin-system reference tables; removing vanished fields on REST
  re-introspection. Details: [`API_DATASOURCES.md`](./API_DATASOURCES.md#not-yet-implemented).
- **Encryption key rotation.** Changing `FERNET_KEY` today makes stored secrets unreadable; support for rotating
  to a new key without re-entering them.

## Data quality & integrity

- **Scheduled quality checks.** Rules and orphan checks always run on demand today.
- **Quality rules for API sources** beyond `custom_sql`.
- **Cross-source referential integrity**: orphan checks between two different datasources (currently reported as
  not verifiable).

## Lineage, SQL & knowledge graph

- **Deeper procedure analysis**: column-level lineage for procedure and function bodies, resolution of dynamic
  SQL (currently flagged, not resolved), and transitive following of calls between procedures.
- **Column lineage for queries sqlglot cannot parse** (they fall back to table lineage today).
- **Server-side graph queries** (paths, N-hop neighbourhood) and knowledge graphs beyond the 500-node cap.

## Client knowledge

- **OCR** of scanned PDFs and **URL crawling** (a URL is fetched as a single page today).
- A UI toggle for using **unreviewed insights**, and manual re-tagging of a document's usage tags.
- **Full-text / vector search** across client documents, and a diff between re-uploaded versions of a document.

Details: [`DATASOURCE_KNOWLEDGE.md`](./DATASOURCE_KNOWLEDGE.md#not-yet-implemented).

## Documentation & reporting

- **Markdown export**, and exports to Confluence / SharePoint.
- **Per-project templates and themes**: cloning and editing built-ins, logo upload.
- **Version history screen** with a diff between versions, and a "stale documentation" badge when the
  underlying data changed after a build.
- **Asynchronous build** for very large documents, and a public share link.
- An optional **LLM narrative block**, and SQL syntax highlighting in exports.

Details: [`DOCUMENTATION_MANAGEMENT.md`](./DOCUMENTATION_MANAGEMENT.md#not-yet-implemented).

## Agents

**Engine & builder** ([`AGENTS_ENGINE.md`](./AGENTS_ENGINE.md#10-not-yet-implemented),
[`AGENT_BUILDER.md`](./AGENT_BUILDER.md#9-not-yet-implemented))

- **Scheduled and webhook triggers** (a run starts from a chat message, a Test Run or a test case today).
- **Run lifecycle**: moving long-paused runs to `abandoned`, cancelling a graph run while it is executing, and
  pauses inside sub-workflows (`call_agent` children).
- **Loops**: enforcing the ForEach concurrency cap (stored, not enforced), nested loops, If over Execute Query,
  and loop items from sources other than a Get Answer node.
- **Retries for nested nodes** (`retry_policy` applies to top-level nodes only).
- **Typed ports on the canvas**, restricting which handles can be connected; semantic (not keyword-based)
  relevance for Filter Relevant Items.
- **Studio quality-of-life**: assertions that validate output against a JSON schema in test cases, pinning a real
  run as a test case, and per-agent trends over time in the run history.

**Autonomous agents** ([`AUTONOMOUS_AGENT.md`](./AUTONOMOUS_AGENT.md#9-not-yet-implemented))

- **Level N3 — full autonomy**: spawning sub-agents with strictly decreasing budgets, procedural memory learned
  from previous runs, and reformulating the objective.
- **More autonomous tools** (`http_tool`, `call_agent`, `filter_relevant_items`, `chunk_input` are registered but
  not executable in an autonomous run), **native provider tool calling**, a generic `tool` node and **MCP**
  servers as tool sources.
- **Role-based escalation routing** (the escalation inbox lists every paused run of the project today).
