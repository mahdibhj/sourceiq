from django.db import migrations

from apps.documentation.seeds import seed_builtin, unseed_builtin


class Migration(migrations.Migration):
    """Seeds the built-in themes and templates defined in
    `apps/documentation/seeds.py` (idempotent: `get_or_create` on the code).
    Once released, a change to the built-ins must ship as its own data
    migration — existing installs never re-run this one."""

    dependencies = [
        ("documentation", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(seed_builtin, unseed_builtin),
    ]
