import unittest
from datetime import datetime, time, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app.config import LOCAL_TIMEZONE
from app.worker import create_todays_draft


class DailyDraftScheduleTests(unittest.IsolatedAsyncioTestCase):
    async def test_waits_until_posting_time(self) -> None:
        today = datetime.now(LOCAL_TIMEZONE).date()
        posting_time = datetime.combine(today, time(10), LOCAL_TIMEZONE)

        with (
            patch("app.worker.POSTING_HOUR", 10),
            patch("app.worker.POSTING_MINUTE", 0),
            patch("app.worker.generate_draft", new_callable=AsyncMock) as generate,
        ):
            await create_todays_draft(posting_time - timedelta(minutes=1))

        generate.assert_not_awaited()

    async def test_creates_todays_draft_when_worker_starts_late(self) -> None:
        today = datetime.now(LOCAL_TIMEZONE).date()
        posting_time = datetime.combine(today, time(10), LOCAL_TIMEZONE)
        generated = SimpleNamespace(
            topic="Focused work",
            post_text="Protect time for complex work.",
            image_search_query="focused developer",
        )
        image = SimpleNamespace(
            url="https://images.unsplash.com/photo-test",
            download_location="https://api.unsplash.com/photos/test",
            credit="Photo credit",
            photographer_name="Photographer",
            photographer_url="https://unsplash.com/@photographer",
            photo_page_url="https://unsplash.com/photos/test",
            alt_text="A focused developer",
        )

        with (
            patch("app.worker.POSTING_HOUR", 10),
            patch("app.worker.POSTING_MINUTE", 0),
            patch("app.worker.get_draft_for_date", return_value=None),
            patch(
                "app.worker.generate_draft",
                new_callable=AsyncMock,
                return_value=generated,
            ) as generate,
            patch(
                "app.worker.find_image",
                new_callable=AsyncMock,
                return_value=image,
            ) as find_image,
            patch(
                "app.worker.create_draft",
                return_value=({"id": "test-draft"}, "approval-token"),
            ) as create_draft,
        ):
            await create_todays_draft(posting_time + timedelta(hours=2))

        posting_date = today.isoformat()
        generate.assert_awaited_once_with(posting_date)
        find_image.assert_awaited_once_with("focused developer")
        self.assertEqual(create_draft.call_args.kwargs["posting_date"], posting_date)
        self.assertEqual(create_draft.call_args.kwargs["scheduled_at"], posting_time)

    async def test_forced_test_run_reissues_only_an_expired_draft(self) -> None:
        today = datetime.now(LOCAL_TIMEZONE).date()
        posting_time = datetime.combine(today, time(10), LOCAL_TIMEZONE)
        generated = SimpleNamespace(
            topic="Test topic",
            post_text="Test content.",
            image_search_query="test image",
        )
        image = SimpleNamespace(
            url="https://images.unsplash.com/photo-test",
            download_location="https://api.unsplash.com/photos/test",
            credit="Photo credit",
            photographer_name="Photographer",
            photographer_url="https://unsplash.com/@photographer",
            photo_page_url="https://unsplash.com/photos/test",
            alt_text="A test image",
        )

        with (
            patch("app.worker.get_draft_for_date", return_value={"status": "EXPIRED"}),
            patch(
                "app.worker.generate_draft",
                new_callable=AsyncMock,
                return_value=generated,
            ),
            patch(
                "app.worker.find_image",
                new_callable=AsyncMock,
                return_value=image,
            ),
            patch(
                "app.worker.create_draft",
                return_value=({"id": "test-draft"}, "new-token"),
            ) as create_draft,
        ):
            await create_todays_draft(posting_time, force=True)

        self.assertTrue(create_draft.call_args.kwargs["reissue_expired"])


if __name__ == "__main__":
    unittest.main()
