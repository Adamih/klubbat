"""Paths and settings. Some can be changed with environment variables."""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
# The site's build reads the same variable.
DATA_DIR = Path(os.environ.get("KLUBBAT_DATA_DIR", BASE_DIR / "data"))
DATABASE = DATA_DIR / "db.sqlite3"
ORIGINALS_DIR = DATA_DIR / "originals"
SNAPSHOTS_DIR = DATA_DIR / "snapshots"
DERIVED_DIR = DATA_DIR / "derived"
LOG_DIR = DATA_DIR / "logs"
LOCK_PATH = DATA_DIR / "ingestion.lock"

SOURCE_USER_AGENT = "klubbat-mvp/0.1 (public-document research)"
DOWNLOAD_CONCURRENCY = int(os.environ.get("DOWNLOAD_CONCURRENCY", "4"))
DOWNLOAD_TIMEOUT = (15.0, 90.0)  # (connect, read) seconds
DOWNLOAD_RETRIES = 3
RETRY_BACKOFF_SECONDS = 2.0
MAX_DOWNLOAD_BYTES = 300 * 1024 * 1024
BACKFILL_YEAR = int(os.environ.get("BACKFILL_YEAR", "2025"))
RECENT_WINDOW_DAYS = int(os.environ.get("RECENT_WINDOW_DAYS", "60"))

# Tesseract's language data, used by xberg for scanned pages.
TESSDATA_PREFIX = str(Path(__file__).resolve().parent / "tessdata")
