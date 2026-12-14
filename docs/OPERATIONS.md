# Operations — TLS deployment, backups, restore, demo database

> The SourceIQ operations manual (compose project `sourceiq`, containers
> `sourceiq_*`): encryption in transit (§1), backups and restore (§2), the
> optional AdventureWorks demo database (§3), and a summary of the operations
> variables (§4).

---

## 1. Deploying with TLS

### 1.1 What the overlay does

`docker-compose.tls.yml` is an **overlay**, not a replacement:

```bash
docker compose -f docker-compose.yml -f docker-compose.tls.yml up -d
```

It adds a `:443` entrypoint, a Let's Encrypt certificate obtained through the
TLS-ALPN challenge, an HTTP→HTTPS redirect **at the entrypoint level** (so no
router can stay reachable in clear text by oversight), forces
`COOKIE_SECURE=true` on the frontend, and removes the direct publication of the
frontend port (`${FRONTEND_PORT}`), which would bypass the proxy and therefore
TLS.

Why an overlay: a development machine has no public domain, so ACME cannot
issue a certificate there. A base file that required one would break the
everyday `docker compose up -d`. Development stays on plain HTTP on
`${PROXY_PORT}`, bound to `127.0.0.1` by default (`PROXY_BIND`,
`FRONTEND_BIND` open it to the network deliberately); a deployment adds one `-f`.

### 1.2 Variables to set first

| Variable | Value | Why |
|---|---|---|
| `PROXY_DOMAIN` | `app.example.com` | The name the certificate is issued for, and the routing rule |
| `ACME_EMAIL` | `ops@example.com` | Let's Encrypt expiry notices |
| `DJANGO_SETTINGS_MODULE` | `config.settings.production` | Refuses to start without the next two |
| `ALLOWED_HOSTS` | `app.example.com` | Django rejects any other `Host` |
| `FRONTEND_URL` | `https://app.example.com` | Explicit CORS; `*` is refused in production |

Ports 80 and 443 must be **reachable from outside**: the TLS-ALPN challenge
goes through 443, the redirect through 80. The overlay publishes them on
`${PROXY_PORT}` / `${PROXY_TLS_PORT}` (8180 / 8443 by default, on every
interface); set 80 and 443 for a deployment.

### 1.3 What the backend refuses at startup

A misconfiguration that would silently void the security model stops the boot
instead (`backend/config/settings/validation.py`, `production.py`):

- **Every profile:** `API_SECRET_KEY` and `FERNET_KEY` left at their
  `.env.example` values (or a `django-insecure-*` / too-short secret key), and
  `DATABASE_URL`, `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND`,
  `CHANNELS_REDIS_URL` or `CACHE_URL` still carrying the example password
  (`change-me-generate-a-real-…`). `ops/backup.sh` likewise refuses the example
  `BACKUP_PASSPHRASE`.
- **`config.settings.production`:** an empty `ALLOWED_HOSTS`,
  `FRONTEND_URL=*`, a malformed `API_THROTTLE_*` rate, and an `anon`, `login`,
  `login_account`, `register` or `connection_test` rate more than ten times its
  default. The `API_THROTTLE_*` overrides exist for the e2e overlay only.

Two production settings that look surprising are deliberate. The BFF reaches
the API as `http://backend:8000`, so the hosts in `INTERNAL_API_HOSTS`
(default `backend`) are appended to `ALLOWED_HOSTS`, and
`SECURE_REDIRECT_EXEMPT = [r"^api/"]` keeps those internal plain-HTTP calls
from being redirected to https (the browser never reaches `/api/` directly:
Traefik routes only `/ws` to the backend).

### 1.4 The two checks to run afterwards

```bash
curl -sI http://app.example.com/login | head -3     # expected: 301 to https://
curl -sI https://app.example.com/login | head -3    # expected: 200, valid certificate
```

Then open the application and confirm a real-time session works — the
WebSocket goes through the same proxy (`/ws/*` → ASGI backend), and it is the
path most easily broken by routing changes.

### 1.5 A pitfall worth knowing

Traefik reads **the whole Docker socket**, so every compose stack on the
machine. Two projects using the obvious router names (`frontend`,
`backend-ws`) make Traefik **drop both definitions** as ambiguous — the
application then answers 404 on every route, which looks like a broken
deployment and has nothing to do with it.

SourceIQ rules it out two ways: every router is prefixed `sourceiq-`, and the
Docker provider is constrained to this stack's compose project
(`--providers.docker.constraints`).

---

## 2. Backups

### 2.1 What is backed up, and what is not

| Item | Backed up | Why |
|---|---|---|
| PostgreSQL database | ✅ `pg_dump -Fc`, encrypted | All client data, encrypted secrets included |
| Media (`volumes/media`) | ✅ tar.gz, encrypted | Documents uploaded by clients |
| `FERNET_KEY` | ❌ **deliberately not** | See §2.3 |
| Code, Docker images | ❌ | Rebuilt from the repository |
| Redis | ❌ | Broker and cache — nothing that isn't rebuilt |
| Demo database (`adventureworks`) | ❌ | Restored from Microsoft's sample at will (§3) |

The `backup` service runs in the stack and executes `ops/backup.sh` **once a
day** at `BACKUP_HOUR` (02:00 UTC by default), keeping `BACKUP_RETENTION_DAYS`
days (30 by default). Its container logs *are* the run history — and the
evidence a review will ask for.

Three design decisions, in the order they get questioned:

- **Encryption comes before writing.** `pg_dump` is piped straight into
  `openssl`: no clear-text copy ever exists on disk, even briefly.
  AES-256-CBC, PBKDF2, 600,000 iterations.
- **Retention runs last**, and only after checking that the new backup is not
  empty. Deleting yesterday's backup before knowing today's is good turns a
  bad night into a lost database.
- **The passphrase never goes through the command line** — `openssl` reads it
  from a file, because a command line is visible to every process on the host.

### 2.2 Checking that a backup exists

```bash
docker logs sourceiq_backup | tail -20
ls -lh volumes/backups/
```

### 2.3 The encryption key is backed up separately, by hand

`FERNET_KEY` encrypts every client secret **inside** the database. Putting it
in the same backup would make that encryption decorative: whoever gets the
archive would get both.

To do once, by a human: copy `FERNET_KEY` and `BACKUP_PASSPHRASE` into a
password manager or a vault, **somewhere other than this machine and other than
the backup storage**. Without `BACKUP_PASSPHRASE` the backups are a pile of
bytes; without `FERNET_KEY` they restore, but every database password, API key
and connection secret is lost.

### 2.4 Restore

```bash
# Test (default): restores into a scratch database, touches nothing else.
docker exec sourceiq_backup sh /ops/restore.sh /backups/db-<timestamp>.dump.enc

# Real restore over the live database: to be typed in full, on purpose.
docker exec -e RESTORE_CONFIRM=yes-overwrite-sourceiq \
  sourceiq_backup \
  sh /ops/restore.sh /backups/db-<timestamp>.dump.enc sourceiq
```

The script refuses to overwrite the live database without the confirmation
variable. That is deliberate: the common case is the periodic restore test,
and a test that overwrites production by default is a test nobody runs again.

The test restore goes into a `restore_check` database. To validate it, compare
row counts of a few tables between the live and the restored database
(`catalog_dstable`, `catalog_dscolumn`, `datasources_datasource`…), check that
an archive starts with OpenSSL's `Salted__` header (it is not readable by
`pg_restore` as is), then drop `restore_check`. Record the date, the backup
size and the backup and restore durations: they are your measured RPO (≤ 24 h
with one backup a day) and RTO.

### 2.5 What remains the operator's responsibility

1. **Off-site storage.** Backups stay on the machine that hosts the database:
   they protect against a logical error (a dropped table, a failed migration),
   **not** against losing the machine. Copy `volumes/backups/` to remote
   storage (Azure Blob, S3, rclone…).
2. **A periodic restore test** (quarterly is a reasonable rhythm), following
   §2.4.

---

## 3. Demo database (AdventureWorks)

An optional SQL Server 2022 container with Microsoft's AdventureWorks sample,
started only with the `demo` compose profile. Everything a user needs is in
[`DEMO.md`](./DEMO.md); what matters to an operator:

- `docker compose up -d` never starts it; `docker compose --profile demo up -d --build`
  does. Commands acting on it need the profile too
  (`docker compose --profile demo ps|logs|rm adventureworks`).
- It requires `DEMO_MSSQL_ACCEPT_EULA=Y` — accepting Microsoft's SQL Server
  licence terms, which only the operator can do — and two passwords
  (`DEMO_MSSQL_SA_PASSWORD`, `DEMO_MSSQL_READER_PASSWORD`). Without them the
  container exits with the reason in its log.
- No port is published; SourceIQ reaches it as `adventureworks:1433` with the
  read-only login `sourceiq_reader`. The host must be listed in
  `DATASOURCES_ALLOWED_PRIVATE_HOSTS`, like any database on a private network.
- Data lives in the named volume `sourceiq_adventureworks_data`, outside
  `volumes/` and outside the backups. Removing the volume resets the demo; the
  next start restores the sample again (about a minute).
- SQL Server needs about 2 GB of RAM and an x86_64 host. Do not run the demo on
  a production deployment: the Developer edition is not licensed for it, and
  `seed_demo` refuses to run under `ENVIRONMENT=production` unless forced.

---

## 4. Operations variables

| Variable | Default | Role |
|---|---|---|
| `PROXY_DOMAIN` | — | Domain served (TLS overlay) |
| `ACME_EMAIL` | — | Let's Encrypt contact (TLS overlay) |
| `PROXY_BIND` / `FRONTEND_BIND` | `127.0.0.1` | Interface the proxy / the direct frontend port listen on (base file) |
| `FRONTEND_PORT` | 3100 | Direct frontend publication (fallback, no WebSocket; removed by the TLS overlay) |
| `PROXY_PORT` / `PROXY_TLS_PORT` | 8180 / 8443 | Published proxy ports |
| `COOKIE_SECURE` | `false` | `true` as soon as TLS is in place (forced by the TLS overlay) |
| `INTERNAL_API_HOSTS` | `backend` | Host names the BFF uses to reach the API, appended to `ALLOWED_HOSTS` in production |
| `API_NUM_PROXIES` | `1` | Trusted proxy hops in front of the API (the BFF); per-IP throttles key on the `X-Forwarded-For` address that many hops back |
| `API_THROTTLE_ANON` / `_USER` / `_LOGIN` / `_LOGIN_ACCOUNT` / `_REGISTER` / `_CONNECTION_TEST` | `60/min` / `2000/hour` / `5/min` / `30/hour` / `10/hour` / `10/min` | Rate limits; leave unset. Production refuses a malformed rate or one more than 10× the default (all but `_USER`) |
| `BACKUP_PASSPHRASE` | — | Encrypts the backups; without it they are unreadable |
| `BACKUP_HOUR` | `2` | UTC hour of the daily backup |
| `BACKUP_RETENTION_DAYS` | `30` | Age beyond which a backup is deleted |
| `BACKUP_ON_START` | `false` | Take a backup immediately when the container starts |
| `DATASOURCES_ALLOWED_PRIVATE_HOSTS` | empty | Hosts (exact names, comma-separated) a datasource may point at although they resolve to a private address — on-premises databases, the demo's `adventureworks`. Applies to the connection test, to saving a datasource and to `http://` API datasources |
| `LLM_AZURE_ENDPOINT_SUFFIXES` | `openai.azure.com`, `cognitiveservices.azure.com`, `services.ai.azure.com` | Host suffixes an Azure OpenAI endpoint may use (https only); extend for a gateway |
| `DEMO_MSSQL_ACCEPT_EULA` | empty | `Y` = the operator accepts the SQL Server licence terms (demo only) |
| `DEMO_MSSQL_SA_PASSWORD` / `DEMO_MSSQL_READER_PASSWORD` | — | Demo SQL Server's SA and read-only login passwords |
| `DEMO_MSSQL_MEMORY_LIMIT_MB` | `2048` | Memory cap of the demo SQL Server |
| `DEMO_USER_USERNAME` / `DEMO_USER_PASSWORD` | `demo` / generated | The user `seed_demo` creates |
