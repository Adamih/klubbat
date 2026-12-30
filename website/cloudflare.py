"""Send the exported site to Cloudflare with Wrangler (see worker/README.md).

What has been published is remembered in data/publish-state.json: a hash per
row in D1. D1 stores the matching revision, so a lost or outdated state file is
noticed and answered with a full upload.
"""

import json
import re
import shutil
import subprocess
import time
from pathlib import Path

import httpx
from django.conf import settings

WORKER_DIR = settings.BASE_DIR / "worker"
STATE_FILE = settings.DATA_DIR / "publish-state.json"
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


def check_login() -> None:
    if shutil.which("npx") is None or not (WORKER_DIR / "node_modules").is_dir():
        raise PublishError("Wrangler is not installed. Run: cd worker && npm install")
    try:
        wrangler("whoami")
    except PublishError as error:
        raise PublishError("Not logged in to Cloudflare. Run: cd worker && npx wrangler login") from error


# --- State -----------------------------------------------------------------


def load_state() -> dict:
    if STATE_FILE.is_file():
        return json.loads(STATE_FILE.read_text())
    return {"database": None}


def save_state(state: dict) -> None:
    temporary = STATE_FILE.with_suffix(".tmp")
    temporary.write_text(json.dumps(state))
    temporary.replace(STATE_FILE)


# --- D1 --------------------------------------------------------------------


def query(sql: str) -> list[dict]:
    output = wrangler("d1", "execute", DATABASE, "--remote", "--json", "--command", sql)
    return json.loads(output[output.index("[") :])[0]["results"]


def database_revision() -> str | None:
    """The revision D1 holds, or None when nothing has been published there."""
    if not query("SELECT name FROM sqlite_master WHERE name = 'meta'"):
        return None
    rows = query("SELECT value FROM meta WHERE key = 'revision'")
    return rows[0]["value"] if rows else None


def database_info() -> dict:
    """Among others database_size (bytes) and rows_written_24h."""
    return json.loads(wrangler("d1", "info", DATABASE, "--json"))


def upload_database(path: Path) -> None:
    """Run the SQL file. D1 undoes all of it if any statement fails."""
    wrangler("d1", "execute", DATABASE, "--remote", "--yes", "--file", str(path))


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
