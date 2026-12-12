import os
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import load_dotenv

load_dotenv()


def required_setting(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Required environment setting {name} is missing")
    return value


APP_SECRET_KEY = required_setting("APP_SECRET_KEY")
DATABASE_PATH = Path(os.getenv("DATABASE_PATH", "data/dailypublisher.sqlite3"))
LINKEDIN_VERSION = os.getenv("LINKEDIN_VERSION", "202611").strip()
POSTING_TIME = os.getenv("POSTING_TIME", "10:00").strip()
POSTING_TIMEZONE = os.getenv("POSTING_TIMEZONE", "Asia/Dhaka").strip()
WORKER_POLL_SECONDS = int(os.getenv("WORKER_POLL_SECONDS", "30"))
MAX_IMAGE_BYTES = int(os.getenv("MAX_IMAGE_BYTES", str(8 * 1024 * 1024)))

try:
    LOCAL_TIMEZONE = ZoneInfo(POSTING_TIMEZONE)
except ZoneInfoNotFoundError as error:
    raise RuntimeError(
        f"Unknown POSTING_TIMEZONE: {POSTING_TIMEZONE}"
    ) from error

if WORKER_POLL_SECONDS < 5:
    raise RuntimeError("WORKER_POLL_SECONDS must be at least 5")

if MAX_IMAGE_BYTES <= 0:
    raise RuntimeError("MAX_IMAGE_BYTES must be positive")

try:
    hour, minute = (int(value) for value in POSTING_TIME.split(":", maxsplit=1))
    if not 0 <= hour <= 23 or not 0 <= minute <= 59:
        raise ValueError
except ValueError as error:
    raise RuntimeError("POSTING_TIME must use 24-hour HH:MM format") from error

POSTING_HOUR = hour
POSTING_MINUTE = minute
