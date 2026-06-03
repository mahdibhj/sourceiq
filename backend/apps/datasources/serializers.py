from django.db import transaction
from rest_framework import serializers

from apps.projects.models import Project

from .api import config as api_config
from .models import ApiConnection, ApiEndpoint, DataExposure, DataSource, DBType
from .net_guard import BlockedTarget, allowed_private_hosts, validate_target_host

# The SQL connection fields, which an API datasource leaves blank
# (API_DATASOURCES.md). `password_encrypted` is the model name behind
# the write-only `password` field.
SQL_CONNECTION_FIELDS = ("host", "port", "database_name", "username", "password_encrypted", "schema_name")
SQL_REQUIRED_FIELDS = ("host", "port", "database_name", "username")


def _raise_if(errors, field):
    if errors:
        raise serializers.ValidationError({field: errors} if field else errors)


class DBTypeSerializer(serializers.ModelSerializer):
    class Meta:
        model = DBType
        fields = ("id", "name", "code", "kind", "driver", "default_port", "is_active")
        read_only_fields = fields


class ApiConnectionSerializer(serializers.ModelSerializer):
    """Nested under `DataSourceSerializer.api_connection` — an API datasource's
    connection, created and updated with it. Field-level shape checks live
    here; the cross-field auth check needs the saved state too, so the parent
    runs it (`DataSourceSerializer._validate_api`)."""

    # Same regime as DataSource.password: write-only, blank on update keeps
    # the stored value.
    auth_secret = serializers.CharField(
        write_only=True, source="auth_secret_encrypted", required=False, allow_blank=True, trim_whitespace=False
    )
    # Whether a secret is stored — never what it is. Lets the form say
    # "a secret is set; leave blank to keep it".
    has_auth_secret = serializers.SerializerMethodField()

    class Meta:
        model = ApiConnection
        fields = (
            "base_url",
            "auth_type",
            "auth_params",
            "auth_secret",
            "has_auth_secret",
            "default_headers",
            "ca_certificate",
            "odata_version",
            "health_path",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("odata_version", "created_at", "updated_at")

    def get_has_auth_secret(self, obj):
        return bool(obj.auth_secret_encrypted)

    def validate_base_url(self, value):
        _raise_if(api_config.validate_base_url(value, allowed_private_hosts()), None)
        return value.rstrip("/")

    def validate_auth_params(self, value):
        _raise_if(api_config.validate_auth_params(value), None)
        return value

    def validate_default_headers(self, value):
        _raise_if(api_config.validate_headers(value), None)
        return value

    def validate_ca_certificate(self, value):
        _raise_if(api_config.validate_ca_certificate(value), None)
        return value

    def validate_health_path(self, value):
        _raise_if(api_config.validate_relative_path(value), None)
        return value


class AdHocConnectionTestSerializer(serializers.Serializer):
    """Validates raw connection fields for a not-yet-saved datasource, so the UI
    can offer "Test connection" before "Save". A SQL type needs the SQL fields,
    an API type an `api_connection` — the same split as DataSourceSerializer."""

    # The datasource doesn't exist yet, so the project is the only thing that
    # can scope this request — it's what the view's permission check resolves
    # a management role against (SECURITY_REVIEW.md C-04). Declared here so the field is part of
    # the published schema, not just an undocumented body key.
    project = serializers.PrimaryKeyRelatedField(queryset=Project.objects.all())
    db_type_id = serializers.PrimaryKeyRelatedField(
        queryset=DBType.objects.filter(is_active=True), source="db_type"
    )
    host = serializers.CharField(required=False)
    port = serializers.IntegerField(required=False)
    database_name = serializers.CharField(required=False)
    username = serializers.CharField(required=False)
    password = serializers.CharField(required=False)
    api_connection = ApiConnectionSerializer(required=False)

    def validate(self, attrs):
        if attrs["db_type"].kind == DBType.Kind.API:
            connection = attrs.get("api_connection")
            if not connection:
                raise serializers.ValidationError({"api_connection": "This field is required."})
            errors = api_config.validate_auth(
                connection.get("auth_type", ApiConnection.AuthType.NONE),
                connection.get("auth_params", {}),
                bool(connection.get("auth_secret_encrypted")),
            )
            _raise_if(errors, "api_connection")
            return attrs
        missing = {
            field: "This field is required."
            for field in ("host", "port", "database_name", "username", "password")
            if attrs.get(field) in (None, "")
        }
        if missing:
            raise serializers.ValidationError(missing)
        return attrs


class DataSourceSerializer(serializers.ModelSerializer):
    db_type = DBTypeSerializer(read_only=True)
    db_type_id = serializers.PrimaryKeyRelatedField(
        queryset=DBType.objects.filter(is_active=True), source="db_type", write_only=True
    )
    password = serializers.CharField(
        write_only=True, source="password_encrypted", required=False, allow_blank=True
    )
    # Present for an API datasource, null for a SQL one (API_DATASOURCES.md).
    api_connection = ApiConnectionSerializer(required=False, allow_null=True)
    origin_system_name = serializers.CharField(source="origin_system.name", read_only=True, default=None)
    # A flag, not a URL — see OriginSystemSerializer.has_logo.
    origin_system_has_logo = serializers.SerializerMethodField()
    # The reference's version *today*, next to the version this datasource
    # imported — the frontend compares the two to offer a re-import.
    origin_system_current_version = serializers.IntegerField(
        source="origin_system.version", read_only=True, default=None
    )

    def get_origin_system_has_logo(self, obj):
        return bool(obj.origin_system and obj.origin_system.logo)

    class Meta:
        model = DataSource
        fields = (
            "id",
            "project",
            "db_type",
            "db_type_id",
            "name",
            "host",
            "port",
            "database_name",
            "schema_name",
            "username",
            "password",
            "api_connection",
            "connection_status",
            "description",
            "description_source",
            "ai_description",
            "last_sync_at",
            "use_unreviewed_insights",
            # How much of the client's real data may reach an LLM provider —
            # writable, because it is the client's decision, not ours
            # (DATA_FLOW.md).
            "llm_data_exposure",
            # Assigned through /datasources/{id}/origin-system/, never by a
            # plain PATCH — assigning is an import, not a field edit.
            "origin_system",
            "origin_system_name",
            "origin_system_has_logo",
            "origin_system_version",
            "origin_system_current_version",
            "created_at",
            "updated_at",
        )
        read_only_fields = (
            "id",
            "project",
            "origin_system",
            "origin_system_name",
            "origin_system_has_logo",
            "origin_system_version",
            "origin_system_current_version",
            "connection_status",
            "ai_description",
            "last_sync_at",
            # Assigned through /datasources/{id}/origin-system/, never by a
            # plain PATCH — assigning is an import, not a field edit.
            "origin_system",
            "origin_system_name",
            "origin_system_has_logo",
            "origin_system_version",
            "origin_system_current_version",
            "created_at",
            "updated_at",
        )

    def validate(self, attrs):
        """The connection fields depend on the datasource's kind: a SQL one
        needs host/port/database/user (required here, not by the model, since
        an API one leaves them blank), an API one needs `api_connection` and
        leaves the SQL fields empty (API_DATASOURCES.md)."""
        attrs = super().validate(attrs)
        instance = self.instance
        db_type = attrs.get("db_type") or (instance.db_type if instance else None)
        if db_type is None:
            return attrs  # db_type_id's own "required" error already covers it
        if instance and db_type.kind != instance.db_type.kind:
            raise serializers.ValidationError(
                {"db_type_id": "A datasource can't switch between a database and an API — create a new one."}
            )

        if db_type.kind == DBType.Kind.API:
            self._validate_api(attrs, instance, db_type)
        else:
            self._validate_sql(attrs, instance)
        return attrs

    def _validate_sql(self, attrs, instance):
        if attrs.get("api_connection") is not None:
            raise serializers.ValidationError({"api_connection": "Only an API datasource has an API connection."})
        attrs.pop("api_connection", None)
        errors = {}
        for field in SQL_REQUIRED_FIELDS:
            if instance is None and field not in attrs:
                errors[field] = "This field is required."
            elif field in attrs and attrs[field] in (None, ""):
                errors[field] = "This field may not be blank."
        if errors:
            raise serializers.ValidationError(errors)

        # The address the platform will connect to, with the stored secret,
        # from inside its own network: the same host guard as the ad hoc
        # test (`net_guard`), applied whenever a host is set or changed — a
        # saved datasource pointing at `postgres`, `redis` or 169.254.169.254
        # would otherwise turn every connection test, preview and profiling
        # run into a probe of the internal network. An on-premises database
        # is declared in DATASOURCES_ALLOWED_PRIVATE_HOSTS.
        host = attrs.get("host", instance.host if instance else None)
        port = attrs.get("port", instance.port if instance else None)
        changed = instance is None or str(host or "").strip() != str(instance.host or "").strip() or (
            str(port or "") != str(instance.port or "")
        )
        if changed:
            try:
                validate_target_host(host, port)
            except BlockedTarget as exc:
                raise serializers.ValidationError({"host": str(exc)}) from exc

    def _validate_api(self, attrs, instance, db_type):
        stray = [
            "password" if field == "password_encrypted" else field
            for field in SQL_CONNECTION_FIELDS
            if attrs.get(field) not in (None, "")
        ]
        if stray:
            raise serializers.ValidationError(
                {field: "Not used by an API datasource — its connection is set in api_connection." for field in stray}
            )

        existing = getattr(instance, "api_connection", None) if instance else None
        connection = attrs.get("api_connection")
        if connection is None:
            # Absent from a PATCH: the stored connection stands. Absent on
            # create, or explicitly null: there would be none.
            if existing is None or "api_connection" in attrs:
                raise serializers.ValidationError({"api_connection": "An API datasource needs its connection settings."})
            return
        if existing is None and "base_url" not in connection:
            raise serializers.ValidationError({"api_connection": {"base_url": ["This field is required."]}})

        # Judge the auth settings on what will be stored once this request is
        # applied — a PATCH changing only the secret must not fail for lack of
        # the auth_type it didn't resend.
        def merged(field, default):
            if field in connection:
                return connection[field]
            return getattr(existing, field) if existing else default

        has_secret = bool(connection.get("auth_secret_encrypted")) or bool(existing and existing.auth_secret_encrypted)
        errors = api_config.validate_auth(
            merged("auth_type", ApiConnection.AuthType.NONE), merged("auth_params", {}), has_secret
        )
        if db_type.code == "odata" and merged("health_path", ""):
            errors.append("'health_path' is for REST APIs — an OData connection is tested on $metadata.")
        _raise_if(errors, "api_connection")

    @transaction.atomic
    def create(self, validated_data):
        connection = validated_data.pop("api_connection", None)
        if validated_data["db_type"].kind == DBType.Kind.SQL and not validated_data.get("password_encrypted"):
            raise serializers.ValidationError({"password": "This field is required."})
        datasource = super().create(validated_data)
        if connection is not None:
            ApiConnection.objects.create(datasource=datasource, **connection)
        return datasource

    @transaction.atomic
    def update(self, instance, validated_data):
        # Local import: `catalog` depends on `datasources` (its tables FK into
        # DataSource), so the way back has to stay inside the function — same
        # rule, and same reason, as apps/catalog/narration.py's import of
        # `knowledge`.
        from apps.catalog.data_exposure import purge_stored_values

        if not validated_data.get("password_encrypted"):
            validated_data.pop("password_encrypted", None)
        connection = validated_data.pop("api_connection", None)
        if connection is not None:
            self._save_api_connection(instance, connection)

        # Tightening the exposure level is retroactive, not merely
        # prospective: a client who switches to "no value ever leaves" is
        # answering "what do you still hold about us?", and the honest answer
        # has to become "nothing". The prompt-side filter already guarantees
        # nothing *leaves* from the moment the field is saved; this drops what
        # was collected before it. Purging after the save, so a failure here
        # can never leave the setting unsaved while the values are gone.
        becomes_metadata_only = (
            validated_data.get("llm_data_exposure") == DataExposure.METADATA_ONLY
            and instance.llm_data_exposure != DataExposure.METADATA_ONLY
        )
        datasource = super().update(instance, validated_data)
        if becomes_metadata_only:
            purge_stored_values(datasource)
        return datasource

    @staticmethod
    def _save_api_connection(datasource, data):
        if not data.get("auth_secret_encrypted"):
            data.pop("auth_secret_encrypted", None)  # blank keeps the stored secret
        existing = getattr(datasource, "api_connection", None)
        if existing is None:
            ApiConnection.objects.create(datasource=datasource, **data)
            return
        for field, value in data.items():
            setattr(existing, field, value)
        existing.save()


class ApiEndpointSerializer(serializers.ModelSerializer):
    """One resource of an API datasource (API_DATASOURCES.md). The
    datasource comes from the URL (`context["datasource"]` on create), never
    from the body."""

    # The catalogued tables this endpoint produced — its root table and any
    # child tables (§8) — so the Endpoints tab can show what it feeds.
    tables = serializers.SerializerMethodField()

    class Meta:
        model = ApiEndpoint
        fields = (
            "id",
            "datasource",
            "name",
            "group",
            "path",
            "query_params",
            "records_path",
            "pagination",
            "primary_key",
            "incremental_field",
            "total_path",
            "odata_entity_type",
            "source",
            "is_active",
            "tables",
            "created_at",
            "updated_at",
        )
        # `source` and `odata_entity_type` are set by discovery (§6.1, §7.1),
        # not typed in.
        read_only_fields = ("id", "datasource", "odata_entity_type", "source", "created_at", "updated_at")
        extra_kwargs = {"group": {"required": False}, "pagination": {"required": False}}

    def get_tables(self, obj):
        return [
            {
                "id": binding.ds_table_id,
                "schema_name": binding.ds_table.schema_name,
                "table_name": binding.ds_table.table_name,
                "json_path": binding.json_path,
            }
            for binding in obj.table_bindings.select_related("ds_table").order_by("json_path")
        ]

    def _datasource(self):
        return self.instance.datasource if self.instance else self.context["datasource"]

    def validate_path(self, value):
        _raise_if(api_config.validate_relative_path(value), None)
        return value

    def validate_query_params(self, value):
        _raise_if(api_config.validate_query_params(value), None)
        return value

    def validate_primary_key(self, value):
        _raise_if(api_config.validate_primary_key(value), None)
        return value

    def validate(self, attrs):
        attrs = super().validate(attrs)
        datasource = self._datasource()
        if datasource.db_type.kind != DBType.Kind.API:
            raise serializers.ValidationError("Endpoints only exist on an API datasource.")
        is_odata = datasource.db_type.code == "odata"

        if self.instance is None:
            attrs.setdefault("group", "odata" if is_odata else "api")
            attrs.setdefault("pagination", {"type": "odata" if is_odata else "none"})
        if "pagination" in attrs:
            _raise_if(api_config.validate_pagination(attrs["pagination"], is_odata), "pagination")
        if is_odata:
            # OData says where the records and the count are (§7.1, §7.3).
            for field in ("records_path", "total_path"):
                if attrs.get(field):
                    raise serializers.ValidationError({field: "Not used by an OData endpoint."})

        # "Try" (`context["dry_run"]`) checks a configuration that isn't being
        # saved — often an existing endpoint's, being edited — so neither
        # uniqueness nor the rename lock applies to it.
        if self.context.get("dry_run"):
            return attrs

        name = attrs.get("name", getattr(self.instance, "name", None))
        clash = ApiEndpoint.objects.filter(datasource=datasource, name=name)
        if self.instance:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise serializers.ValidationError({"name": "This datasource already has an endpoint with this name."})

        # The name and group *are* the catalogued tables' names: renaming
        # under them would leave the catalog describing tables no endpoint
        # produces any more.
        if self.instance and self.instance.table_bindings.exists():
            renamed = [f for f in ("name", "group") if f in attrs and attrs[f] != getattr(self.instance, f)]
            if renamed:
                raise serializers.ValidationError(
                    {
                        f: "This endpoint's tables are already in the catalog — remove them from the catalog first."
                        for f in renamed
                    }
                )
        return attrs

    def create(self, validated_data):
        return super().create({**validated_data, "datasource": self.context["datasource"]})


class ApiEndpointProposalSerializer(ApiEndpointSerializer):
    """A discovery proposal the user kept (`bulk-create`). The same checks as
    a hand-made endpoint, plus the two fields only discovery may set: where
    it came from, and — for OData — the entity type."""

    source = serializers.ChoiceField(choices=ApiEndpoint.Source.choices, required=False)
    odata_entity_type = serializers.CharField(max_length=500, required=False, allow_blank=True)

    class Meta(ApiEndpointSerializer.Meta):
        read_only_fields = ("id", "datasource", "created_at", "updated_at")

    def validate(self, attrs):
        attrs = super().validate(attrs)
        if attrs.get("odata_entity_type") and self._datasource().db_type.code != "odata":
            raise serializers.ValidationError({"odata_entity_type": "Only an OData endpoint has an entity type."})
        return attrs
