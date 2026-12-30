from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from website import publish


class Command(BaseCommand):
    help = "Export the public site's page shells and database for the Cloudflare Worker (worker/)."

    def add_arguments(self, parser):
        parser.add_argument("--out", type=Path, default=settings.BASE_DIR / "worker" / "build")

    def handle(self, *args, **options):
        out = options["out"]
        shells = publish.export_assets(out / "public")
        statements = publish.export_database(out / "database.sql")
        size = (out / "database.sql").stat().st_size / 1_000_000
        self.stdout.write(self.style.SUCCESS(f"{shells} shells, {statements} SQL statements ({size:.0f} MB) in {out}"))
