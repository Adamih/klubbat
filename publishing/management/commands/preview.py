from django.core.management.base import BaseCommand, CommandError

from ingestion import pipeline
from publishing import cloudflare, export


class Command(BaseCommand):
    help = "Build the public site and run it on this computer, the way Cloudflare will."

    def add_arguments(self, parser):
        parser.add_argument("--port", type=int, default=8787)
        parser.add_argument("--no-build", action="store_true", help="Show the site as it was last built.")

    def handle(self, port, no_build, **options):
        try:
            cloudflare.check_installed()
            if not no_build:
                self.build()
            self.stdout.write(self.style.SUCCESS(f"Starting http://localhost:{port}/ (stop with Ctrl+C)"))
            cloudflare.wrangler("dev", "--port", str(port), show_output=True)
        except cloudflare.PublishError as error:
            raise CommandError(str(error)) from error
        except KeyboardInterrupt:
            pass

    def build(self):
        # Ingestion must not change the database halfway through.
        with pipeline.ingestion_lock() as acquired:
            if not acquired:
                raise CommandError("Another ingestion run is in progress. Use --no-build to show the last build.")
            self.stdout.write("Building pages and data (about a minute) ...")
            out = cloudflare.WORKER_DIR / "build"
            known = cloudflare.known_state(cloudflare.LOCAL)
            assets = export.export_assets(out / "public")
            database = export.export_database(out / "database.sql", known)
        for path in assets["missing"]:
            self.stderr.write(f"Link to a page that does not exist: {path}")
        self.stdout.write(f"{assets['changed']} pages and files changed, {database['rows']} database rows to write")
        if database["rows"] or known is None:
            cloudflare.update_database(cloudflare.LOCAL, out / "database.sql", database["state"])
