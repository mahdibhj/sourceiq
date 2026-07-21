from django.db import migrations

KPI_DOMAINS = [
    {"name": "Finance", "code": "finance", "description": "Revenue, cost, margin, and profitability metrics."},
    {"name": "Sales", "code": "sales", "description": "Pipeline, deal, and revenue-generation metrics."},
    {"name": "Operations", "code": "operations", "description": "Throughput, fulfillment, and efficiency metrics."},
    {"name": "Marketing", "code": "marketing", "description": "Acquisition, campaign, and engagement metrics."},
    {"name": "Customer", "code": "customer", "description": "Retention, satisfaction, and customer lifecycle metrics."},
    {"name": "HR", "code": "hr", "description": "Headcount, hiring, and workforce metrics."},
]


def seed_kpi_domains(apps, schema_editor):
    KpiDomain = apps.get_model("kpis", "KpiDomain")
    for entry in KPI_DOMAINS:
        KpiDomain.objects.get_or_create(code=entry["code"], defaults=entry)


def unseed_kpi_domains(apps, schema_editor):
    KpiDomain = apps.get_model("kpis", "KpiDomain")
    KpiDomain.objects.filter(code__in=[entry["code"] for entry in KPI_DOMAINS]).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("kpis", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(seed_kpi_domains, unseed_kpi_domains),
    ]
