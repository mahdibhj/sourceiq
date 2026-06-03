from django.db import migrations

# The engines SourceIQ ships a connector for (apps/datasources/connectors).
# A new connector adds its row here, in a new migration, alongside its code.
DB_TYPES = [
    {"name": "PostgreSQL", "code": "postgresql", "kind": "sql", "driver": "postgresql+psycopg2", "default_port": 5432},
    {"name": "MSSQL", "code": "mssql", "kind": "sql", "driver": "mssql+pymssql", "default_port": 1433},
    {"name": "REST API", "code": "rest_api", "kind": "api", "driver": "http", "default_port": 443},
    {"name": "OData", "code": "odata", "kind": "api", "driver": "odata", "default_port": 443},
]


def seed_db_types(apps, schema_editor):
    DBType = apps.get_model("datasources", "DBType")
    for entry in DB_TYPES:
        DBType.objects.get_or_create(code=entry["code"], defaults={**entry, "is_active": True})


def unseed_db_types(apps, schema_editor):
    DBType = apps.get_model("datasources", "DBType")
    DBType.objects.filter(code__in=[entry["code"] for entry in DB_TYPES]).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("datasources", "0002_initial"),
    ]

    operations = [
        migrations.RunPython(seed_db_types, unseed_db_types),
    ]
