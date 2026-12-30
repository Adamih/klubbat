"""Send the exported site to Cloudflare with Wrangler (see worker/README.md), or
to Wrangler's local copy of Cloudflare, for a preview.

What each database holds is remembered in a file in data/: a hash per row. The
database stores the matching revision, so a lost or outdated file is noticed and
answered with a full upload.
"""

import json
import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

import httpx
from django.conf import settings

from . import export

WORKER_DIR = settings.BASE_DIR / "worker"
DATABASE = "klubbat"

# Limits of Cloudflare's free plan.
MAX_FILES = 20_000
MAX_FILE_BYTES = 25 * 1024 * 1024
MAX_DATABASE_BYTES = 500_000_000
MAX_ROWS_PER_DAY = 100_000
# D1 stores the exported SQL with the search index on top: measured 294 MB for 180 MB.
DATABASE_BYTES_PER_SQL_BYTE = 1.7


class PublishError(Exception):
    pass


@dataclass(frozen=True)
class Database:
    flag: str
    state_file: Path


REMOTE = Database("--remote", settings.DATA_DIR / "publish-state.json")
LOCAL = Database("--local", settings.DATA_DIR / "preview-state.json")


def wrangler(*args: str, show_output: bool = False) -> str:
    """Run Wrangler in worker/ and return what it printed."""
    command = ["npx", "wrangler", *args]
    result = subprocess.run(
        command,
        cwd=WORKER_DIR,
        stdin=subprocess.DEVNULL,
        stdout=None if show_output else subprocess.PIPE,
        stderr=None if show_output else subprocess.PIPE,
        text=True,
    )
    if result.returncode:
        output = ((result.stdout or "") + (result.stderr or "")).strip()
        raise PublishError(f"wrangler {' '.join(args[:3])} failed:\n{output[-2000:]}")
    return result.stdout or ""


def check_installed() -> None:
    if shutil.which("npx") is None or not (WORKER_DIR / "node_modules").is_dir():
        raise PublishError("Wrangler is not installed. Run: cd worker && npm install")


def check_login() -> None:
    try:
        wrangler("whoami")
    except PublishError as error:
        raise PublishError("Not logged in to Cloudflare. Run: cd worker && npx wrangler login") from error


# --- D1 --------------------------------------------------------------------


def query(database: Database, sql: str) -> list[dict]:
    output = wrangler("d1", "execute", DATABASE, database.flag, "--json", "--command", sql)
    return json.loads(output[output.index("[") :])[0]["results"]


def _revision(database: Database) -> str | None:
    """The revision the database holds, or None when nothing has been put there."""
    if not query(database, "SELECT name FROM sqlite_master WHERE name = 'meta'"):
        return None
    rows = query(database, "SELECT value FROM meta WHERE key = 'revision'")
    return rows[0]["value"] if rows else None


def known_state(database: Database) -> dict | None:
    """What the database holds, or None when that is unknown and all of it has to
    be uploaded."""
    if not database.state_file.is_file():
        return None
    state = json.loads(database.state_file.read_text())["database"]
    if state and state["schema"] == export.schema_version() and state["revision"] == _revision(database):
        return state
    return None


def update_database(database: Database, path: Path, state: dict) -> None:
    """Run the SQL file, and remember the state it leads to. D1 undoes all of the
    file if any statement fails."""
    wrangler("d1", "execute", DATABASE, database.flag, "--yes", "--file", str(path))
    temporary = database.state_file.with_suffix(".tmp")
    temporary.write_text(json.dumps({"database": state}))
    temporary.replace(database.state_file)


def database_info() -> dict:
    """Among others database_size (bytes) and rows_written_24h."""
    return json.loads(wrangler("d1", "info", DATABASE, "--json"))


# --- Worker and static files -----------------------------------------------


def deploy() -> str:
    """Upload the Worker and its files (Wrangler skips unchanged ones). Returns the site's address."""
    output = wrangler("deploy")
    match = re.search(r"https://\S+", output[output.index("Deployed") :])
    if not match:
        raise PublishError(f"No address in Wrangler's output:\n{output[-1000:]}")
    return match.group(0)


def wait_until_live(site: str, build: str, seconds: int = 180) -> None:
    """Cloudflare rolls a new version out over a minute or so. Wait until the
    site has answered with this build several times in a row."""
    deadline = time.monotonic() + seconds
    in_a_row = 0
    with httpx.Client(timeout=15) as client:
        while in_a_row < 5:
            if time.monotonic() > deadline:
                raise PublishError(f"{site} does not show the new version after {seconds} s")
            try:
                response = client.get(f"{site}/_shell/build.txt")
                in_a_row = in_a_row + 1 if response.text.strip() == build else 0
            except httpx.HTTPError:
                in_a_row = 0
            time.sleep(2)
