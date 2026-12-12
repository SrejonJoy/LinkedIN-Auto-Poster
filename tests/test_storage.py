import sqlite3
import tempfile
import unittest
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from app import storage
from app.config import LOCAL_TIMEZONE


class StorageTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        patcher = patch.object(
            storage,
            "DATABASE_PATH",
            Path(temporary_directory.name) / "test.sqlite3",
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        storage.initialize_database()

    def create_draft(
        self,
        scheduled_at: datetime,
        posting_date: str | None = None,
    ):
        return storage.create_draft(
            posting_date=(
                posting_date
                or datetime.now(LOCAL_TIMEZONE).date().isoformat()
            ),
            scheduled_at=scheduled_at,
            topic="Testing",
            content="A sample post",
            image_url="https://example.test/image.jpg",
            image_data=b"image-bytes",
            image_mime="image/jpeg",
            image_credit="Photo credit",
        )

    def test_only_valid_token_can_approve_once(self) -> None:
        created = self.create_draft(datetime.now(timezone.utc) + timedelta(hours=1))
        self.assertIsNotNone(created)
        draft, token = created

        self.assertFalse(storage.apply_approval(draft["id"], "wrong", True))
        self.assertEqual(storage.get_draft(draft["id"])["status"], "PENDING_APPROVAL")
        self.assertTrue(storage.apply_approval(draft["id"], token, True))
        self.assertEqual(storage.get_draft(draft["id"])["status"], "APPROVED")
        self.assertFalse(storage.apply_approval(draft["id"], token, False))

    def test_threaded_approval_can_be_applied_without_a_body_token(self) -> None:
        created = self.create_draft(datetime.now(timezone.utc) + timedelta(hours=1))
        self.assertIsNotNone(created)
        draft, _ = created

        self.assertTrue(storage.apply_approval(draft["id"], None, True))
        self.assertEqual(storage.get_draft(draft["id"])["status"], "APPROVED")

    def test_approval_after_daily_time_publishes_immediately(self) -> None:
        today = datetime.now(LOCAL_TIMEZONE).date()
        posting_date = today.isoformat()
        scheduled_at = datetime.combine(today, time(10), LOCAL_TIMEZONE)
        approval_time = datetime.combine(today, time(23, 30), LOCAL_TIMEZONE)
        created = self.create_draft(scheduled_at, posting_date)
        self.assertIsNotNone(created)
        draft, token = created

        self.assertTrue(
            storage.apply_approval(
                draft["id"],
                token,
                True,
                now=approval_time,
            )
        )
        claimed = storage.claim_approved_drafts(approval_time)
        self.assertEqual([item["id"] for item in claimed], [draft["id"]])
        self.assertEqual(storage.get_draft(draft["id"])["status"], "PUBLISHING")

    def test_approval_after_midnight_expires(self) -> None:
        today = datetime.now(LOCAL_TIMEZONE).date()
        yesterday = today - timedelta(days=1)
        posting_date = yesterday.isoformat()
        scheduled_at = datetime.combine(yesterday, time(10), LOCAL_TIMEZONE)
        midnight = datetime.combine(today, time.min, LOCAL_TIMEZONE)
        created = self.create_draft(scheduled_at, posting_date)
        self.assertIsNotNone(created)
        draft, token = created

        self.assertFalse(
            storage.apply_approval(
                draft["id"],
                token,
                True,
                now=midnight,
            )
        )
        self.assertEqual(storage.get_draft(draft["id"])["status"], "EXPIRED")

    def test_approved_draft_expires_if_worker_misses_midnight(self) -> None:
        today = datetime.now(LOCAL_TIMEZONE).date()
        yesterday = today - timedelta(days=1)
        posting_date = yesterday.isoformat()
        scheduled_at = datetime.combine(yesterday, time(10), LOCAL_TIMEZONE)
        approved_at = datetime.combine(yesterday, time(23, 30), LOCAL_TIMEZONE)
        midnight = datetime.combine(today, time.min, LOCAL_TIMEZONE)
        created = self.create_draft(scheduled_at, posting_date)
        self.assertIsNotNone(created)
        draft, token = created

        self.assertTrue(
            storage.apply_approval(
                draft["id"],
                token,
                True,
                now=approved_at,
            )
        )
        self.assertEqual(storage.expire_unpublished_drafts(midnight), 1)
        self.assertEqual(storage.get_draft(draft["id"])["status"], "EXPIRED")

    def test_expired_draft_can_be_reissued_with_a_new_token(self) -> None:
        today = datetime.now(LOCAL_TIMEZONE).date()
        posting_date = today.isoformat()
        scheduled_at = datetime.combine(today, time(10), LOCAL_TIMEZONE)
        created = self.create_draft(scheduled_at, posting_date)
        self.assertIsNotNone(created)
        draft, old_token = created
        with sqlite3.connect(storage.DATABASE_PATH) as connection:
            connection.execute(
                "UPDATE post_drafts SET status = 'EXPIRED' WHERE id = ?",
                (draft["id"],),
            )

        reissued = storage.create_draft(
            posting_date=posting_date,
            scheduled_at=scheduled_at,
            topic="A fresh test",
            content="A new approval should be required.",
            image_url="https://example.test/new-image.jpg",
            image_credit="New photo credit",
            reissue_expired=True,
        )

        self.assertIsNotNone(reissued)
        updated_draft, new_token = reissued
        self.assertEqual(updated_draft["id"], draft["id"])
        self.assertNotEqual(old_token, new_token)
        self.assertEqual(updated_draft["status"], "PENDING_APPROVAL")
        self.assertEqual(updated_draft["topic"], "A fresh test")
        self.assertFalse(
            storage.apply_approval(
                updated_draft["id"],
                old_token,
                True,
            )
        )
        self.assertTrue(
            storage.apply_approval(
                updated_draft["id"],
                new_token,
                True,
            )
        )

    def test_access_token_is_encrypted_in_database(self) -> None:
        token = "linkedin-access-token-secret"
        storage.save_linkedin_account(
            member_urn="urn:li:person:test",
            display_name="Test Profile",
            access_token=token,
            refresh_token="linkedin-refresh-token-secret",
            access_expires_at=datetime.now(timezone.utc) + timedelta(days=1),
            refresh_expires_at=None,
        )

        connection = sqlite3.connect(storage.DATABASE_PATH)
        try:
            row = connection.execute(
                "SELECT access_token_encrypted FROM linkedin_account"
            ).fetchone()
        finally:
            connection.close()

        self.assertNotIn(token.encode("utf-8"), row[0])
        self.assertEqual(storage.get_linkedin_account()["access_token"], token)

    def test_processed_approval_message_is_idempotent(self) -> None:
        message_id = "<approval@example.test>"

        self.assertFalse(storage.is_approval_message_processed(message_id))
        storage.mark_approval_message_processed(message_id)
        storage.mark_approval_message_processed(message_id)

        self.assertTrue(storage.is_approval_message_processed(message_id))

    def test_category_selection_requires_token_and_moves_to_selected(self) -> None:
        posting_date = datetime.now(LOCAL_TIMEZONE).date().isoformat()
        created = storage.create_category_request(posting_date)
        self.assertIsNotNone(created)
        request, token = created

        self.assertFalse(
            storage.apply_category_selection(
                request["id"],
                "wrong-token",
                "sql",
                "",
            )
        )
        self.assertTrue(
            storage.apply_category_selection(
                request["id"],
                token,
                "sql",
                "",
            )
        )
        self.assertEqual(
            storage.selected_category_requests()[0]["category"],
            "sql",
        )

    def test_category_selection_can_be_applied_without_a_body_token(self) -> None:
        posting_date = datetime.now(LOCAL_TIMEZONE).date().isoformat()
        created = storage.create_category_request(posting_date)
        self.assertIsNotNone(created)
        request, _ = created

        self.assertTrue(
            storage.apply_category_selection(
                request["id"],
                None,
                "banking_ai",
                "",
            )
        )
        self.assertEqual(
            storage.selected_category_requests()[0]["category"],
            "banking_ai",
        )

    def test_failed_category_retry_is_limited_to_today_without_a_draft(self) -> None:
        posting_date = datetime.now(LOCAL_TIMEZONE).date().isoformat()
        created = storage.create_category_request(posting_date)
        self.assertIsNotNone(created)
        request, token = created
        self.assertTrue(
            storage.apply_category_selection(
                request["id"],
                token,
                "banking_ai",
                "",
            )
        )
        storage.mark_category_request_failed(request["id"], "temporary failure")

        self.assertTrue(storage.retry_failed_category_request(request["id"]))
        self.assertEqual(
            storage.selected_category_requests()[0]["id"],
            request["id"],
        )
        self.assertFalse(storage.retry_failed_category_request(request["id"]))

    def test_multiple_drafts_can_be_created_for_one_day(self) -> None:
        posting_date = datetime.now(LOCAL_TIMEZONE).date().isoformat()
        scheduled_at = datetime.now(LOCAL_TIMEZONE)

        first = self.create_draft(scheduled_at, posting_date)
        second = self.create_draft(scheduled_at, posting_date)

        self.assertIsNotNone(first)
        self.assertIsNotNone(second)
        self.assertNotEqual(first[0]["id"], second[0]["id"])

    def test_existing_draft_table_gets_unsplash_metadata_columns(self) -> None:
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        database_path = Path(temporary_directory.name) / "legacy.sqlite3"
        with patch.object(storage, "DATABASE_PATH", database_path):
            connection = sqlite3.connect(database_path)
            try:
                connection.execute(
                    """
                    CREATE TABLE post_drafts (
                        id TEXT PRIMARY KEY,
                        posting_date TEXT NOT NULL UNIQUE,
                        scheduled_at TEXT NOT NULL,
                        topic TEXT NOT NULL,
                        content TEXT NOT NULL,
                        image_url TEXT NOT NULL,
                        image_data BLOB NOT NULL,
                        image_mime TEXT NOT NULL,
                        image_credit TEXT NOT NULL,
                        approval_token_encrypted BLOB NOT NULL,
                        approval_token_hash TEXT NOT NULL,
                        status TEXT NOT NULL,
                        email_sent_at TEXT,
                        linkedin_post_id TEXT,
                        error TEXT,
                        created_at TEXT NOT NULL,
                        published_at TEXT
                    )
                    """
                )
                connection.commit()
            finally:
                connection.close()

            storage.initialize_database()

            posting_date = datetime.now(LOCAL_TIMEZONE).date().isoformat()
            scheduled_at = datetime.now(LOCAL_TIMEZONE)
            first = storage.create_draft(
                posting_date=posting_date,
                scheduled_at=scheduled_at,
                topic="First",
                content="First post",
                image_url="https://example.test/first.jpg",
                image_credit="Credit",
            )
            second = storage.create_draft(
                posting_date=posting_date,
                scheduled_at=scheduled_at,
                topic="Second",
                content="Second post",
                image_url="https://example.test/second.jpg",
                image_credit="Credit",
            )
            self.assertIsNotNone(first)
            self.assertIsNotNone(second)

            connection = sqlite3.connect(database_path)
            try:
                columns = {
                    row[1]
                    for row in connection.execute(
                        "PRAGMA table_info(post_drafts)"
                    )
                }
            finally:
                connection.close()
        self.assertTrue(
            {
                "image_download_location",
                "photographer_name",
                "photographer_url",
                "photo_page_url",
                "image_alt_text",
            }.issubset(columns)
        )


if __name__ == "__main__":
    unittest.main()
