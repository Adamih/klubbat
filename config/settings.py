"""Django settings for the Klubbat MVP."""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


SECRET_KEY = "unused"  # Django needs one; nothing is signed

INSTALLED_APPS = ["django.contrib.contenttypes", "core", "ingestion"]

# --- SQLite: single database file under data/ (gitignored, persistent) ---
DATA_DIR = BASE_DIR / "data"
ORIGINALS_DIR = DATA_DIR / "originals"
SNAPSHOTS_DIR = DATA_DIR / "snapshots"
DERIVED_DIR = DATA_DIR / "derived"
LOG_DIR = DATA_DIR / "logs"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": DATA_DIR / "db.sqlite3",
    }
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LANGUAGE_CODE = "sv"
TIME_ZONE = "Europe/Stockholm"
USE_I18N = True
USE_TZ = True

# --- Ingestion behaviour ---
SOURCE_USER_AGENT = "klubbat-mvp/0.1 (public-document research)"
DOWNLOAD_CONCURRENCY = int(os.environ.get("DOWNLOAD_CONCURRENCY", "4"))
DOWNLOAD_TIMEOUT = (15.0, 90.0)  # (connect, read) seconds
DOWNLOAD_RETRIES = 3
RETRY_BACKOFF_SECONDS = 2.0
MAX_DOWNLOAD_BYTES = 300 * 1024 * 1024
BACKFILL_YEAR = int(os.environ.get("BACKFILL_YEAR", "2025"))
RECENT_WINDOW_DAYS = int(os.environ.get("RECENT_WINDOW_DAYS", "60"))

# --- OCR toolchain (tesseract, used by xberg for scanned pages) ---
TESSDATA_PREFIX = str(BASE_DIR / "tessdata")

# --- Logging: console INFO, rotating file DEBUG ---
LOG_DIR.mkdir(parents=True, exist_ok=True)
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "simple": {"format": "{asctime} {levelname} {name}: {message}", "style": "{"},
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "simple",
        },
        "file": {
            "class": "logging.handlers.RotatingFileHandler",
            "filename": str(LOG_DIR / "app.log"),
            "maxBytes": 5 * 1024 * 1024,
            "backupCount": 5,
            "encoding": "utf-8",
            "formatter": "simple",
        },
    },
    "root": {"handlers": ["console", "file"], "level": "INFO"},
    "loggers": {
        "ingestion": {"level": "DEBUG"},
    },
}
