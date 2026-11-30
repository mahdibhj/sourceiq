"""`python manage.py seed_demo` — the AdventureWorks demo workspace.

See `apps/projects/demo_seed.py` for what it builds and docs/DEMO.md for how
to run the demo database it reads.
"""

import time

from django.core.management.base import BaseCommand, CommandError

from apps.projects.demo_seed import DemoSeedError, is_production, seed_demo


class Command(BaseCommand):
    help = "Creates (or refreshes) the AdventureWorks demo user, project and datasource, and catalogs the source."

    def add_arguments(self, parser):
        parser.add_argument(
            "--force",
            action="store_true",
            help="Run even when ENVIRONMENT=production. A demo user with a known password does not belong there.",
        )
        parser.add_argument("--host", help="Demo SQL Server host (default: DEMO_MSSQL_HOST or 'adventureworks').")
        parser.add_argument("--port", type=int, help="Demo SQL Server port (default: 1433).")

    def handle(self, *args, **options):
        if is_production() and not options["force"]:
            raise CommandError(
                "Refusing to seed demo data in production (ENVIRONMENT=production). Pass --force if you really mean it."
            )

        started = time.monotonic()
        self.stdout.write("Seeding the AdventureWorks demo…")
        try:
            report = seed_demo(host=options.get("host"), port=options.get("port"), log=self.stdout.write)
        except DemoSeedError as exc:
            raise CommandError(str(exc)) from exc

        self.stdout.write("")
        for label, seconds, detail in report.steps:
            self.stdout.write(f"  {label:<16} {seconds:6.1f}s  {detail}")
        self.stdout.write("")
        self.stdout.write(self.style.SUCCESS(f"Demo ready in {time.monotonic() - started:.0f}s."))
        self.stdout.write(f"  Project: AdventureWorks demo (#{report.project_id}), datasource #{report.datasource_id}")
        if report.generated_password:
            self.stdout.write(
                self.style.WARNING(
                    f"  Log in as '{report.username}' with password: {report.generated_password}\n"
                    "  (generated now and shown only once — set DEMO_USER_PASSWORD in .env to choose it)"
                )
            )
        else:
            self.stdout.write(f"  Log in as '{report.username}' (password unchanged: DEMO_USER_PASSWORD or the one printed at first run).")
