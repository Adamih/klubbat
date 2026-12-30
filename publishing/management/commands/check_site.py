import logging
import random
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

import httpx
from django.core.management.base import BaseCommand, CommandError

from publishing import cloudflare

# Pages the Worker puts together, and something each must contain.
DYNAMIC = {
    "/?q=skola": '<li class="result">',
    "/rostningar/": '<li class="vote-row">',
    "/beslut/": '<li class="decision-row">',
}


class Command(BaseCommand):
    help = "Check that a running site shows the pages last built here, and that search and lists answer."

    def add_arguments(self, parser):
        parser.add_argument("url", nargs="?", default="http://localhost:8787")
        parser.add_argument("--sample", type=int, default=300, help="How many pages to compare; 0 for all.")

    def handle(self, url, sample, **options):
        logging.getLogger("httpx").setLevel(logging.WARNING)
        root = cloudflare.WORKER_DIR / "build" / "public"
        files = {f"/{file.parent.relative_to(root)}/": file for file in root.rglob("index.html")}
        if not files:
            raise CommandError("Nothing has been built here. Run: manage.py export_site")
        paths = sorted(files)
        if 0 < sample < len(paths):
            paths = random.sample(paths, sample)

        with httpx.Client(base_url=url.rstrip("/"), timeout=60) as client:

            def problem(path):
                try:
                    response = client.get(path if path in DYNAMIC else quote(path))
                except httpx.HTTPError as error:
                    return f"{path}: {error!r}"
                if response.status_code != 200:
                    return f"{path}: status {response.status_code}"
                if path in DYNAMIC:
                    return None if DYNAMIC[path] in response.text else f"{path}: no rows"
                return None if response.content == files[path].read_bytes() else f"{path}: not the page built here"

            with ThreadPoolExecutor(6) as pool:
                problems = [p for p in pool.map(problem, [*DYNAMIC, *paths]) if p]
        for line in problems[:20]:
            self.stderr.write(line)
        if problems:
            raise CommandError(f"{len(problems)} of {len(paths) + len(DYNAMIC)} pages are wrong.")
        self.stdout.write(self.style.SUCCESS(f"{len(paths)} pages, search and lists: all correct."))
