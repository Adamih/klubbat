from django.core.management.base import BaseCommand

from ingestion import pipeline
from ingestion.adapters import ADAPTERS


class Command(BaseCommand):
    help = "Create the Authority/Body rows for configured sources (idempotent)."

    def handle(self, *args, **options):
        for adapter_cls in ADAPTERS:
            body = pipeline.ensure_source(adapter_cls)
            self.stdout.write(self.style.SUCCESS(f"Source ready: {body} (id={body.pk})"))