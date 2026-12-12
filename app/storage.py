import base64
import hashlib
import hmac
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Generator

from cryptography.fernet import Fernet

from app.config import APP_SECRET_KEY, DATABASE_PATH, LOCAL_TIMEZONE


@contextmanager
def _connection() -> Generator[sqlite3.Connection, None, None]:
    Path(DATABASE_PATH).parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DATABASE_PATH, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA journal_mode=WAL")
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def _cipher() -> Fernet:
    key = hashlib.sha256(APP_SECRET_KEY.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def _approval_hash(token: str) -> str:
    return hmac.new(
        APP_SECRET_KEY.encode("utf-8"),
        token.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def initialize_database() -> None:
    with _connection() as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS linkedin_account (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                member_urn TEXT NOT NULL,
                display_name TEXT,
                access_token_encrypted BLOB NOT NULL,
                refresh_token_encrypted BLOB,
                access_expires_at TEXT NOT NULL,
                refresh_expires_at TEXT,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS post_drafts (
                id TEXT PRIMARY KEY,
                posting_date TEXT NOT NULL UNIQUE,
                scheduled_at TEXT NOT NULL,
                topic TEXT NOT NULL,
                content TEXT NOT NULL,
                image_url TEXT NOT NULL,
                image_download_location TEXT NOT NULL DEFAULT '',
                image_data BLOB NOT NULL,
                image_mime TEXT NOT NULL,
                image_credit TEXT NOT NULL,
                photographer_name TEXT NOT NULL DEFAULT '',
                photographer_url TEXT NOT NULL DEFAULT '',
                photo_page_url TEXT NOT NULL DEFAULT '',
                image_alt_text TEXT NOT NULL DEFAULT '',
                approval_token_encrypted BLOB NOT NULL,
                approval_token_hash TEXT NOT NULL,
                status TEXT NOT NULL,
                email_sent_at TEXT,
                linkedin_post_id TEXT,
                error TEXT,
                created_at TEXT NOT NULL,
                published_at TEXT
            );

            CREATE TABLE IF NOT EXISTS processed_approval_messages (
                message_id TEXT PRIMARY KEY,
                processed_at TEXT NOT NULL
            );
            """
        )
        columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(post_drafts)")
        }
        migrations = {
            "image_download_location": "TEXT NOT NULL DEFAULT ''",
            "photographer_name": "TEXT NOT NULL DEFAULT ''",
            "photographer_url": "TEXT NOT NULL DEFAULT ''",
            "photo_page_url": "TEXT NOT NULL DEFAULT ''",
            "image_alt_text": "TEXT NOT NULL DEFAULT ''",
        }
        for column, definition in migrations.items():
            if column not in columns:
                connection.execute(
                    f"ALTER TABLE post_drafts ADD COLUMN {column} {definition}"
                )


def is_approval_message_processed(message_id: str) -> bool:
    with _connection() as connection:
        row = connection.execute(
            "SELECT 1 FROM processed_approval_messages WHERE message_id = ?",
            (message_id,),
        ).fetchone()
    return row is not None


def mark_approval_message_processed(message_id: str) -> None:
    if not message_id:
        raise ValueError("Approval message is missing its Message-ID")
    with _connection() as connection:
        connection.execute(
            """
            INSERT OR IGNORE INTO processed_approval_messages
                (message_id, processed_at)
            VALUES (?, ?)
            """,
            (message_id, datetime.now(timezone.utc).isoformat()),
        )


def save_linkedin_account(
    *,
    member_urn: str,
    display_name: str | None,
    access_token: str,
    refresh_token: str | None,
    access_expires_at: datetime,
    refresh_expires_at: datetime | None,
) -> None:
    cipher = _cipher()
    with _connection() as connection:
        connection.execute(
            """
            INSERT INTO linkedin_account (
                id, member_urn, display_name, access_token_encrypted,
                refresh_token_encrypted, access_expires_at,
                refresh_expires_at, updated_at
            ) VALUES (1, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                member_urn = excluded.member_urn,
                display_name = excluded.display_name,
                access_token_encrypted = excluded.access_token_encrypted,
                refresh_token_encrypted = excluded.refresh_token_encrypted,
                access_expires_at = excluded.access_expires_at,
                refresh_expires_at = excluded.refresh_expires_at,
                updated_at = excluded.updated_at
            """,
            (
                member_urn,
                display_name,
                cipher.encrypt(access_token.encode("utf-8")),
                (
                    cipher.encrypt(refresh_token.encode("utf-8"))
                    if refresh_token
                    else None
                ),
                access_expires_at.astimezone(timezone.utc).isoformat(),
                (
                    refresh_expires_at.astimezone(timezone.utc).isoformat()
                    if refresh_expires_at
                    else None
                ),
                datetime.now(timezone.utc).isoformat(),
            ),
        )


def get_linkedin_account() -> dict[str, Any] | None:
    with _connection() as connection:
        row = connection.execute(
            "SELECT * FROM linkedin_account WHERE id = 1"
        ).fetchone()
    if row is None:
        return None

    cipher = _cipher()
    return {
        "member_urn": row["member_urn"],
        "display_name": row["display_name"],
        "access_token": cipher.decrypt(
            row["access_token_encrypted"]
        ).decode("utf-8"),
        "refresh_token": (
            cipher.decrypt(row["refresh_token_encrypted"]).decode("utf-8")
            if row["refresh_token_encrypted"]
            else None
        ),
        "access_expires_at": datetime.fromisoformat(row["access_expires_at"]),
        "refresh_expires_at": (
            datetime.fromisoformat(row["refresh_expires_at"])
            if row["refresh_expires_at"]
            else None
        ),
    }


def create_draft(
    *,
    posting_date: str,
    scheduled_at: datetime,
    topic: str,
    content: str,
    image_url: str,
    image_credit: str,
    image_download_location: str = "",
    image_data: bytes = b"",
    image_mime: str = "",
    photographer_name: str = "",
    photographer_url: str = "",
    photo_page_url: str = "",
    image_alt_text: str = "",
    reissue_expired: bool = False,
) -> tuple[dict[str, Any], str] | None:
    token = secrets.token_urlsafe(24)
    draft_id = secrets.token_urlsafe(12)
    cipher = _cipher()
    now = datetime.now(timezone.utc).isoformat()

    with _connection() as connection:
        cursor = connection.execute(
            """
            INSERT INTO post_drafts (
                id, posting_date, scheduled_at, topic, content, image_url,
                image_download_location, image_data, image_mime, image_credit,
                photographer_name, photographer_url, photo_page_url,
                image_alt_text,
                approval_token_encrypted, approval_token_hash, status,
                created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING_APPROVAL', ?)
            ON CONFLICT(posting_date) DO UPDATE SET
                scheduled_at = excluded.scheduled_at,
                topic = excluded.topic,
                content = excluded.content,
                image_url = excluded.image_url,
                image_download_location = excluded.image_download_location,
                image_data = excluded.image_data,
                image_mime = excluded.image_mime,
                image_credit = excluded.image_credit,
                photographer_name = excluded.photographer_name,
                photographer_url = excluded.photographer_url,
                photo_page_url = excluded.photo_page_url,
                image_alt_text = excluded.image_alt_text,
                approval_token_encrypted = excluded.approval_token_encrypted,
                approval_token_hash = excluded.approval_token_hash,
                status = 'PENDING_APPROVAL',
                email_sent_at = NULL,
                linkedin_post_id = NULL,
                error = NULL,
                created_at = excluded.created_at,
                published_at = NULL
            WHERE ? AND post_drafts.status = 'EXPIRED'
            """,
            (
                draft_id,
                posting_date,
                scheduled_at.astimezone(timezone.utc).isoformat(),
                topic,
                content,
                image_url,
                image_download_location,
                sqlite3.Binary(image_data),
                image_mime,
                image_credit,
                photographer_name,
                photographer_url,
                photo_page_url,
                image_alt_text,
                cipher.encrypt(token.encode("utf-8")),
                _approval_hash(token),
                now,
                int(reissue_expired),
            ),
        )
        if cursor.rowcount == 0:
            return None

    draft = get_draft_for_date(posting_date)
    if draft is None:
        raise RuntimeError("Inserted draft could not be read back from SQLite")
    return draft, token


def get_draft(draft_id: str) -> dict[str, Any] | None:
    with _connection() as connection:
        row = connection.execute(
            "SELECT * FROM post_drafts WHERE id = ?", (draft_id,)
        ).fetchone()
    return dict(row) if row else None


def get_draft_for_date(posting_date: str) -> dict[str, Any] | None:
    with _connection() as connection:
        row = connection.execute(
            "SELECT * FROM post_drafts WHERE posting_date = ?",
            (posting_date,),
        ).fetchone()
    return dict(row) if row else None


def pending_email_drafts() -> list[dict[str, Any]]:
    with _connection() as connection:
        rows = connection.execute(
            """
            SELECT * FROM post_drafts
            WHERE status = 'PENDING_APPROVAL' AND email_sent_at IS NULL
            """
        ).fetchall()
    drafts = [dict(row) for row in rows]
    cipher = _cipher()
    for draft in drafts:
        draft["approval_token"] = cipher.decrypt(
            draft["approval_token_encrypted"]
        ).decode("utf-8")
    return drafts


def mark_email_sent(draft_id: str) -> None:
    with _connection() as connection:
        connection.execute(
            """
            UPDATE post_drafts SET email_sent_at = ?
            WHERE id = ? AND status = 'PENDING_APPROVAL'
            """,
            (datetime.now(timezone.utc).isoformat(), draft_id),
        )


def apply_approval(
    draft_id: str,
    token: str,
    approve: bool,
    now: datetime | None = None,
) -> bool:
    local_today = (now or datetime.now(LOCAL_TIMEZONE)).astimezone(
        LOCAL_TIMEZONE
    ).date().isoformat()
    with _connection() as connection:
        row = connection.execute(
            """
            SELECT approval_token_hash, status, posting_date
            FROM post_drafts WHERE id = ?
            """,
            (draft_id,),
        ).fetchone()
        if row is None or row["status"] != "PENDING_APPROVAL":
            return False
        if row["posting_date"] < local_today:
            connection.execute(
                "UPDATE post_drafts SET status = 'EXPIRED' WHERE id = ?",
                (draft_id,),
            )
            return False
        if not hmac.compare_digest(row["approval_token_hash"], _approval_hash(token)):
            return False
        status = "APPROVED" if approve else "REJECTED"
        cursor = connection.execute(
            """
            UPDATE post_drafts SET status = ?
            WHERE id = ? AND status = 'PENDING_APPROVAL'
            """,
            (status, draft_id),
        )
        return cursor.rowcount == 1


def expire_unpublished_drafts(now: datetime) -> int:
    local_today = now.astimezone(LOCAL_TIMEZONE).date().isoformat()
    with _connection() as connection:
        cursor = connection.execute(
            """
            UPDATE post_drafts SET status = 'EXPIRED'
            WHERE status IN ('PENDING_APPROVAL', 'APPROVED')
                AND posting_date < ?
            """,
            (local_today,),
        )
        return cursor.rowcount


def claim_approved_drafts(now: datetime) -> list[dict[str, Any]]:
    local_today = now.astimezone(LOCAL_TIMEZONE).date().isoformat()
    claimed: list[dict[str, Any]] = []
    with _connection() as connection:
        rows = connection.execute(
            """
            SELECT id FROM post_drafts
            WHERE status = 'APPROVED' AND posting_date = ?
            """,
            (local_today,),
        ).fetchall()
        for row in rows:
            cursor = connection.execute(
                """
                UPDATE post_drafts SET status = 'PUBLISHING'
                WHERE id = ? AND status = 'APPROVED'
                """,
                (row["id"],),
            )
            if cursor.rowcount == 1:
                draft = connection.execute(
                    "SELECT * FROM post_drafts WHERE id = ?", (row["id"],)
                ).fetchone()
                claimed.append(dict(draft))
    return claimed


def mark_published(draft_id: str, linkedin_post_id: str | None) -> None:
    with _connection() as connection:
        connection.execute(
            """
            UPDATE post_drafts SET status = 'PUBLISHED',
                linkedin_post_id = ?, published_at = ?, error = NULL
            WHERE id = ? AND status = 'PUBLISHING'
            """,
            (
                linkedin_post_id,
                datetime.now(timezone.utc).isoformat(),
                draft_id,
            ),
        )


def mark_failed(draft_id: str, error: str) -> None:
    with _connection() as connection:
        connection.execute(
            """
            UPDATE post_drafts SET status = 'FAILED', error = ?
            WHERE id = ? AND status = 'PUBLISHING'
            """,
            (error[:2000], draft_id),
        )
