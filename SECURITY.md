# Security Policy

SourceIQ connects to databases and APIs and can send metadata to an LLM
provider, so we take security reports seriously.

## Supported versions

SourceIQ is under active development. Security fixes are made on the `main`
branch and included in the next release; please make sure you can reproduce an
issue on the latest `main` before reporting it.

## Reporting a vulnerability

**Please do not report security vulnerabilities through public GitHub issues,
discussions or pull requests.**

Report them privately through GitHub's private vulnerability reporting: go to
the repository's **Security** tab and click **Report a vulnerability** (see
[GitHub's documentation](https://docs.github.com/en/code-security/security-advisories/guidance-on-reporting-and-writing-information-about-vulnerabilities/privately-reporting-a-security-vulnerability)).
Only the maintainers can see the report.

Please include:

- the affected component (backend app, frontend screen, connector, deployment file),
- the version or commit you tested,
- steps to reproduce or a proof of concept,
- the impact as you understand it (e.g. cross-organization data access,
  write access to an analysed source, secret disclosure, SSRF).

Don't include real credentials or data from a real data source.

## What to expect

- We acknowledge reports within a few business days.
- We investigate, keep you informed of progress, and agree on a disclosure
  timeline with you — typically within 90 days of the report.
- Once a fix is released we publish a GitHub security advisory and, if you
  wish, credit you for the discovery.

Please give us a reasonable time to fix the issue before any public
disclosure, and avoid privacy violations, data destruction and service
disruption while researching — test only against your own deployment.

## Security model

The security design — read-only connectors, encrypted secrets, the module ×
verb permission model, what data leaves the platform and towards which LLM
provider, and the known limitations — is described in
[`docs/SECURITY_REVIEW.md`](./docs/SECURITY_REVIEW.md) and
[`docs/DATA_FLOW.md`](./docs/DATA_FLOW.md). Deployment hardening (TLS, secrets,
backups) is covered in [`docs/OPERATIONS.md`](./docs/OPERATIONS.md).
