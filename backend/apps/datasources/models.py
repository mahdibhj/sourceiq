from django.conf import settings
from django.db import models

from config.encryption import EncryptedTextField

from apps.projects.models import Project


class DBType(models.Model):
    class Kind(models.TextChoices):
        # A database reached through a driver: host, port, database, user.
        SQL = "sql", "SQL database"
        # An HTTP API (REST or OData) — configured through `ApiConnection`
        # instead of the SQL connection fields (API_DATASOURCES.md).
        API = "api", "API"

    name = models.CharField(max_length=100)
    code = models.SlugField(unique=True)
    kind = models.CharField(max_length=10, choices=Kind.choices, default=Kind.SQL)
    driver = models.CharField(max_length=100)
    default_port = models.PositiveIntegerField()
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return self.name


class DataExposure(models.TextChoices):
    """How much of a datasource's real data may be put in an LLM prompt.

    Declared at module level, not nested in `DataSource`, because the catalog
    app's enforcement point imports it and importing a nested class from
    another app reads worse than it works.

    The three levels are ordered, and each answers a question a client's
    security review actually asks:

    - `full` — records of real rows may leave. Best documentation quality; the
      Schema Narrator sees what a column really contains.
    - `no_sample_rows` — no row ever leaves, but aggregated values still do
      (a status column's 20 distinct values, a date column's min and max). A
      value domain is not a record about a person: this is the level most
      clients land on once the distinction is explained.
    - `metadata_only` — no value of any kind leaves. Names, types, keys and
      counts only. At this level the platform doesn't merely refrain from
      sending values: it stops **reading** them from the client's database
      (see `catalog.profiling`), and purges any it had already stored.
    """

    FULL = "full", "Full — sample rows and observed values"
    NO_SAMPLE_ROWS = "no_sample_rows", "No sample rows — aggregated values only"
    METADATA_ONLY = "metadata_only", "Structure only — no value ever leaves"


class DataSource(models.Model):
    class ConnectionStatus(models.TextChoices):
        UNTESTED = "untested", "Untested"
        OK = "ok", "OK"
        FAILED = "failed", "Failed"

    class DescriptionSource(models.TextChoices):
        GENERATED = "generated", "Generated"
        MANUAL = "manual", "Manual"
        IMPORTED = "imported", "Imported"

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="datasources")
    db_type = models.ForeignKey(DBType, on_delete=models.PROTECT, related_name="datasources")
    name = models.CharField(max_length=255)
    # The SQL connection fields. Blank for an API datasource, whose connection
    # lives in `ApiConnection` — the serializer, not the model, requires them
    # for a SQL one (API_DATASOURCES.md), because only it knows the kind.
    host = models.CharField(max_length=255, blank=True, default="")
    port = models.PositiveIntegerField(null=True, blank=True)
    database_name = models.CharField(max_length=255, blank=True, default="")
    schema_name = models.CharField(max_length=255, null=True, blank=True)
    username = models.CharField(max_length=255, blank=True, default="")
    password_encrypted = EncryptedTextField(blank=True, default="")
    connection_status = models.CharField(
        max_length=20, choices=ConnectionStatus.choices, default=ConnectionStatus.UNTESTED
    )
    description = models.TextField(blank=True, default="")
    description_source = models.CharField(max_length=20, choices=DescriptionSource.choices, blank=True, default="")
    ai_description = models.TextField(blank=True, default="")
    last_sync_at = models.DateTimeField(null=True, blank=True)
    # Which known source system this connection is an install of (SAP B1,
    # Dynamics 365…), so its catalogue can be documented from the platform-level
    # reference instead of from scratch — see apps/origin_systems. SET_NULL:
    # retiring a reference must not delete a client's datasource.
    origin_system = models.ForeignKey(
        "origin_systems.OriginSystem",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="datasources",
    )
    # The reference version the last import came from, so "the reference has
    # been updated since you imported" is answerable without guessing.
    origin_system_version = models.PositiveIntegerField(null=True, blank=True)
    # Whether AI agents may use knowledge insights a human hasn't reviewed yet
    # (they're labelled "UNVERIFIED" in the prompt either way — see
    # DATASOURCE_KNOWLEDGE.md). On by default: gating on review would mean
    # an uploaded document changes nothing until someone clicks, which reads as
    # a broken feature. Turn it off for a datasource where only vetted
    # documentation may influence generation.
    use_unreviewed_insights = models.BooleanField(default=True)
    # How much of the client's actual data may reach an LLM provider for this
    # connection — the answer to "where does our data go?", made a setting the
    # client owns rather than a property of our code (DATA_FLOW.md).
    #
    # Only the Schema Narrator is affected, because it is the only agent that
    # ever puts values in a prompt; every other agent works from names, types
    # and keys, at every level.
    llm_data_exposure = models.CharField(
        max_length=20,
        choices=DataExposure.choices,
        default=DataExposure.FULL,
    )
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.name} ({self.db_type.code})"

    @property
    def is_api(self):
        return self.db_type.kind == DBType.Kind.API


class ApiConnection(models.Model):
    """How to reach an API datasource — the API counterpart of DataSource's
    host/port/database/user fields (API_DATASOURCES.md). A separate O2O
    model rather than eight more columns left empty on every SQL datasource,
    a one-to-one extension rather than a wider base table.
    """

    class AuthType(models.TextChoices):
        NONE = "none", "None"
        API_KEY = "api_key", "API key"
        BEARER = "bearer", "Bearer token"
        BASIC = "basic", "Basic"
        OAUTH2_CLIENT_CREDENTIALS = "oauth2_client_credentials", "OAuth2 client credentials"
        # A POST to a login path that answers with session cookies — SAP B1
        # Service Layer's mode (API_DATASOURCES.md).
        SESSION_LOGIN = "session_login", "Session login"

    class ODataVersion(models.TextChoices):
        V4 = "4", "OData v4"
        V2 = "2", "OData v2"

    datasource = models.OneToOneField(DataSource, on_delete=models.CASCADE, related_name="api_connection")
    base_url = models.URLField(max_length=1000)
    auth_type = models.CharField(max_length=40, choices=AuthType.choices, default=AuthType.NONE)
    # The non-secret half of the authentication (header name, token_url,
    # client_id, username…). The secret half never goes here.
    auth_params = models.JSONField(default=dict, blank=True)
    # The secret half only — same regime as DataSource.password_encrypted:
    # write-only in the API, never read back, never in a prompt.
    auth_secret_encrypted = EncryptedTextField(blank=True, default="")
    default_headers = models.JSONField(default=dict, blank=True)
    # PEM of a private CA (an on-premise SAP B1 often has one). There is no
    # "skip TLS verification" switch: the client's CA is added instead.
    ca_certificate = models.TextField(blank=True, default="")
    # Detected from $metadata by the connection test, never typed in.
    odata_version = models.CharField(max_length=2, choices=ODataVersion.choices, blank=True, default="")
    # REST only: the path "Test connection" calls. Blank = base_url itself.
    health_path = models.CharField(max_length=500, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.datasource.name} → {self.base_url}"


class ApiEndpoint(models.Model):
    """One resource of an API — the API counterpart of "a table the database
    exposes", and what the "pick tables to introspect" dialog lists for an API
    datasource (API_DATASOURCES.md)."""

    class Source(models.TextChoices):
        MANUAL = "manual", "Manual"
        OPENAPI = "openapi", "OpenAPI import"
        ODATA_METADATA = "odata_metadata", "OData $metadata"

    datasource = models.ForeignKey(DataSource, on_delete=models.CASCADE, related_name="api_endpoints")
    # Becomes DsTable.table_name.
    name = models.SlugField(max_length=255)
    # Becomes DsTable.schema_name.
    group = models.SlugField(max_length=255, default="api")
    # Relative to ApiConnection.base_url — never an absolute URL.
    path = models.CharField(max_length=1000)
    query_params = models.JSONField(default=dict, blank=True)
    # Where the array of records sits in a response ("data.items"). Blank:
    # the response *is* the array. Always blank for OData, which knows.
    records_path = models.CharField(max_length=500, blank=True, default="")
    # {"type": "none" | "page" | "offset" | "cursor" | "link_header" | "next_url" | "odata", ...params}
    pagination = models.JSONField(default=dict, blank=True)
    primary_key = models.JSONField(default=list, blank=True)
    incremental_field = models.CharField(max_length=255, blank=True, default="")
    total_path = models.CharField(max_length=500, blank=True, default="")
    odata_entity_type = models.CharField(max_length=500, blank=True, default="")
    source = models.CharField(max_length=20, choices=Source.choices, default=Source.MANUAL)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("datasource", "name")
        ordering = ("group", "name")

    def __str__(self):
        return f"{self.group}.{self.name} ({self.path})"


class ApiTableBinding(models.Model):
    """Which part of which endpoint's JSON a catalogued table comes from — one
    endpoint yields its root table plus one child table per nested array
    (API_DATASOURCES.md). Lets a preview know what to fetch for a
    table a query names, without adding API fields to `catalog`'s models."""

    ds_table = models.OneToOneField("catalog.DsTable", on_delete=models.CASCADE, related_name="api_binding")
    endpoint = models.ForeignKey(ApiEndpoint, on_delete=models.CASCADE, related_name="table_bindings")
    # "" for the root table; "lines", "lines.taxes"… for a child table.
    json_path = models.CharField(max_length=500, blank=True, default="")
    parent = models.ForeignKey("self", on_delete=models.CASCADE, null=True, blank=True, related_name="children")
    # How to read this table's rows out of a record, written by introspection
    # from `api.flatten.infer_schema`: {"array_path": [keys from the parent's
    # row element to this table's array], "columns": {column name: [keys]}}.
    # A preview reads values through it and never re-derives a name, so it
    # produces exactly the columns the catalog describes (§8).
    layout = models.JSONField(default=dict, blank=True)

    def __str__(self):
        return f"{self.endpoint} [{self.json_path or 'root'}]"
