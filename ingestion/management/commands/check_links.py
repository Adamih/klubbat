import random

from django.core.management.base import BaseCommand, CommandError

from core.models import Document
from ingestion import links


class Command(BaseCommand):
    help = "Check that the links to the municipalities' PDFs work and that the files are unchanged in size."

    def add_arguments(self, parser):
        parser.add_argument("--sample", type=int, help="Check this many links, picked at random, instead of all.")

    def handle(self, *args, **options):
        documents = Document.objects.exclude(current_version=None).order_by("pk")
        found = list(documents.values_list("current_version__original_url", "current_version__size_bytes"))
        if options["sample"]:
            found = random.sample(found, min(options["sample"], len(found)))
        problems = links.check_all(found)
        for url, problem in problems:
            self.stdout.write(f"{problem}: {url}")
        if problems:
            raise CommandError(f"{len(problems)} of {len(found)} links need attention.")
        self.stdout.write(self.style.SUCCESS(f"All {len(found)} links work."))
