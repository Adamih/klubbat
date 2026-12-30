import hashlib

from django.core.management.base import BaseCommand, CommandError

from ingestion import pipeline
from website import cloudflare, publish


class Command(BaseCommand):
    help = "Publish the site to Cloudflare. Only what changed since the last time is uploaded."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Export and check the limits, but upload nothing.")
        parser.add_argument("--skip-files", action="store_true", help="Leave new PDFs for a later run.")

    def handle(self, *args, **options):
        try:
            # Ingestion must not change the database halfway through.
            with pipeline.ingestion_lock() as acquired:
                if not acquired:
                    raise CommandError("Another ingestion run is in progress.")
                self.publish(**options)
        except cloudflare.PublishError as error:
            raise CommandError(str(error)) from error

    def publish(self, dry_run, skip_files, **options):
        cloudflare.check_login()
        state = cloudflare.load_state()
        published = state["database"]
        if published and (
            published["schema"] != publish.schema_version() or published["revision"] != cloudflare.database_revision()
        ):
            self.stdout.write("The database on Cloudflare is not the one last published from here: uploading all of it.")
            published = None

        self.stdout.write("Exporting pages and data ...")
        out = cloudflare.WORKER_DIR / "build"
        assets = publish.export_assets(out / "public")
        database = publish.export_database(out / "database.sql", published)
        for path in assets["missing"]:
            self.stderr.write(f"Link to a page that does not exist: {path}")

        files = cloudflare.stored_files()
        new_files = sorted(set(files) - set(state["files"]))
        self.stdout.write(
            f"Pages and files: {assets['files']} ({assets['changed']} changed, {assets['removed']} removed)\n"
            f"Database rows: {database['rows']} to write\n"
            f"PDFs: {len(new_files)} to upload ({sum(files[key] for key in new_files) / 1e6:.0f} MB)"
        )
        self.check_limits(assets, database, files, published)
        if dry_run:
            self.stdout.write("Dry run: nothing was uploaded.")
            return

        # Search results link to PDFs and pages, so those go first.
        if new_files and not skip_files:
            self.stdout.write("Uploading PDFs ...")
            cloudflare.upload_files(new_files, state, self.stdout.write)
        self.stdout.write("Uploading pages ...")
        build = self.stamp(out / "public")
        site = cloudflare.deploy()
        if database["rows"] or published is None:
            self.stdout.write("Updating the database ...")
            cloudflare.upload_database(out / "database.sql")
            state["database"] = database["state"]
            cloudflare.save_state(state)
        self.stdout.write("Waiting for Cloudflare to switch to the new version ...")
        cloudflare.wait_until_live(site, build)
        self.stdout.write(self.style.SUCCESS(f"Published: {site}"))

    @staticmethod
    def stamp(public) -> str:
        """Write a fingerprint of the files among them, to recognise this build by."""
        digest = hashlib.sha256()
        target = public / "_shell" / "build.txt"
        for file in sorted(public.rglob("*")):
            if file.is_file() and file != target:
                digest.update(f"{file.relative_to(public)}\0".encode() + hashlib.sha256(file.read_bytes()).digest())
        build = digest.hexdigest()[:20]
        target.write_text(build)
        return build

    def check_limits(self, assets, database, files, published):
        """Stop before anything is uploaded if it would not fit the free plan."""
        info = cloudflare.database_info()
        size = database["bytes"] * cloudflare.DATABASE_BYTES_PER_SQL_BYTE
        if published:
            size += info["database_size"]
        # Past the daily limit D1 also stops answering searches. The limit is per
        # UTC day; counting the last 24 hours errs on the safe side.
        rows = database["rows"] + info["rows_written_24h"] if database["rows"] else 0
        checks = (
            ("files on the site", assets["files"] + 1, cloudflare.MAX_FILES),
            ("bytes in the largest page", assets["largest"], cloudflare.MAX_FILE_BYTES),
            ("bytes in the database (estimate)", int(size), cloudflare.MAX_DATABASE_BYTES),
            ("database rows written within 24 hours", rows, cloudflare.MAX_ROWS_PER_DAY),
            ("bytes of PDFs", sum(files.values()), cloudflare.MAX_BUCKET_BYTES),
        )
        problems = []
        for label, value, limit in checks:
            if value > limit:
                problems.append(f"{label}: {value:,} is over the limit of {limit:,}")
            elif value > limit * 0.8:
                self.stderr.write(self.style.WARNING(f"Close to a limit: {label}: {value:,} of {limit:,}"))
        if problems:
            raise CommandError("Not published, Cloudflare's free plan would not fit it:\n" + "\n".join(problems))
