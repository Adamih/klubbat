from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from publishing import export


class Command(BaseCommand):
    help = "Export the public site's page shells and database for the Cloudflare Worker (worker/)."

    def add_arguments(self, parser):
        parser.add_argument("--out", type=Path, default=settings.BASE_DIR / "worker" / "build")

    def handle(self, *args, **options):
        out = options["out"]
        assets = export.export_assets(out / "public")
        database = export.export_database(out / "database.sql")
        for path in assets["missing"]:
            self.stderr.write(f"Link to a page that does not exist: {path}")
        self.stdout.write(
            self.style.SUCCESS(
                f"{assets['files']} files ({assets['changed']} changed, {assets['removed']} removed) and "
                f"{database['bytes'] / 1_000_000:.0f} MB of SQL in {out}"
            )
        )
