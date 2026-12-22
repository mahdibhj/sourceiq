# Changelog

All notable changes to SourceIQ are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [0.1.2] — 2026-12-21

### Fixed

- Every Claude call failed: the default model, `claude-sonnet-4-5`, was retired on 2026-11-30 (404).
  Claude now defaults to `claude-opus-5-6`. Claude calls no longer send `temperature`, which current
  models reject, and leave room in `max_tokens` for adaptive thinking (16,000 instead of 4,096).

### Changed

- The New query dialog pre-selects the datasource when the project has only one.
- The demo guide explains how to turn on the AI features and suggests two live steps.

## [0.1.1] — 2026-12-21

### Fixed

- The demo database no longer fails to restart on an existing volume: its setup waited only for the SA
  login, not for AdventureWorks to finish recovering (SQL Server Msg 904), and restarted in a loop.

### Changed

- Dependency updates: GitHub Actions, the frontend's minor and patch updates, `django-cors-headers` 4.9,
  `pyyaml` 6.0.5, `coverage` 7.18. Dependabot now groups minor and patch updates and no longer proposes
  major versions of the Docker base images.

## [0.1.0] — 2026-12-21

First public release.

### Added

- **Connect**: PostgreSQL, SQL Server, REST and OData datasources, with encrypted, write-only credentials,
  a connection test and a guard against private hosts that are not explicitly allowed.
- **Discover**: what each source exposes compared with the catalogue; selective introspection of schemas,
  tables, columns, keys and declared relations; API endpoint discovery from OpenAPI or OData `$metadata`.
- **Profile**: row counts, null and distinct counts, min/max and value domains per column, with project-wide
  coverage.
- **Analyze**: profiling-based findings, configurable quality rules (not null, unique, ranges, patterns,
  accepted values, custom SQL) and referential-integrity (orphan) checks; declared, imported and
  AI-interpreted relationships, validated by a human.
- **Explore**: query → table and column-level lineage (sqlglot), static analysis of views, procedures and
  functions, a knowledge graph, read-only SQL worksheets and chat, business rules and KPIs traced to the
  columns that compute them.
- **Document**: versioned documents from templates and themes, exported to HTML, PDF and Word.
- **AI Insights (beta)**: Agents Studio and Agents Workspace, with Claude, ChatGPT or Azure OpenAI; every
  call logged with its token usage and cost.
- Organizations, projects and a per-module permission matrix; audit log and access review export.
- A one-command demo on Microsoft's AdventureWorks 2022 (`docker compose --profile demo`,
  `manage.py seed_demo`), see [`docs/DEMO.md`](docs/DEMO.md).

### Security

- Every query against a source goes through a single read-only path: one `SELECT`/`WITH` statement,
  row caps, timeouts, a read-only session (PostgreSQL) or a rolled-back transaction (SQL Server).
- The findings of the pre-release review and their fixes are in
  [`docs/SECURITY_REVIEW.md`](docs/SECURITY_REVIEW.md). Report vulnerabilities privately, see
  [`SECURITY.md`](SECURITY.md).

[0.1.2]: https://github.com/mahdibhj/sourceiq/releases/tag/v0.1.2
[0.1.1]: https://github.com/mahdibhj/sourceiq/releases/tag/v0.1.1
[0.1.0]: https://github.com/mahdibhj/sourceiq/releases/tag/v0.1.0
