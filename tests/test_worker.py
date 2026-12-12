import unittest
from datetime import datetime, time, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app.config import LOCAL_TIMEZONE
from app.worker import (
    create_category_request_for_today,
    create_selected_category_drafts,
    publish_approved_drafts,
)


class CategoryWorkflowTests(unittest.IsolatedAsyncioTestCase):
    async def test_category_email_request_waits_until_scheduled_time(self) -> None:
        today = datetime.now(LOCAL_TIMEZONE).date()
        posting_time = datetime.combine(today, time(10), LOCAL_TIMEZONE)

        with (
            patch("app.worker.POSTING_HOUR", 10),
            patch("app.worker.POSTING_MINUTE", 0),
            patch("app.worker.create_category_request") as create,
        ):
            await create_category_request_for_today(
                posting_time - timedelta(minutes=1)
            )

        create.assert_not_called()

    async def test_category_email_request_is_created_after_schedule(self) -> None:
        today = datetime.now(LOCAL_TIMEZONE).date()
        posting_time = datetime.combine(today, time(10), LOCAL_TIMEZONE)

        with (
            patch("app.worker.POSTING_HOUR", 10),
            patch("app.worker.POSTING_MINUTE", 0),
            patch("app.worker.get_category_request_for_date", return_value=None),
            patch(
                "app.worker.create_category_request",
                return_value=({"id": "request-id"}, "token"),
            ) as create,
        ):
            await create_category_request_for_today(
                posting_time + timedelta(hours=2)
            )

        create.assert_called_once_with(today.isoformat())

    async def test_selected_category_uses_prompt_generator_and_creates_preview_draft(
        self,
    ) -> None:
        today = datetime.now(LOCAL_TIMEZONE).date()
        generated = SimpleNamespace(
            topic="Safer SQL updates",
            post_text="Use a transaction for related updates.",
            image_search_query="database transaction",
        )
        image = SimpleNamespace(
            url="https://images.unsplash.com/photo-test",
            download_location="https://api.unsplash.com/photos/test",
            credit="Photo credit",
            photographer_name="Photographer",
            photographer_url="https://unsplash.com/@photographer",
            photo_page_url="https://unsplash.com/photos/test",
            alt_text="Database work",
        )

        with (
            patch(
                "app.worker.selected_category_requests",
                return_value=[
                    {
                        "id": "request-id",
                        "posting_date": today.isoformat(),
                        "category": "sql",
                        "source": "",
                    }
                ],
            ),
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
                return_value=({"id": "draft-id"}, "approval-token"),
            ) as create_draft,
        ):
            await create_selected_category_drafts()

        generate.assert_awaited_once_with(today.isoformat(), "sql", "")
        find_image.assert_awaited_once_with("database transaction")
        self.assertEqual(
            create_draft.call_args.kwargs["category_request_id"],
            "request-id",
        )
        self.assertEqual(create_draft.call_args.kwargs["topic"], "Safer SQL updates")

    async def test_selected_category_skips_image_search_when_query_is_empty(
        self,
    ) -> None:
        today = datetime.now(LOCAL_TIMEZONE).date()
        generated = SimpleNamespace(
            topic="A useful banking insight",
            post_text="Review model decisions before automating.",
            image_search_query="",
        )

        with (
            patch(
                "app.worker.selected_category_requests",
                return_value=[
                    {
                        "id": "request-id",
                        "posting_date": today.isoformat(),
                        "category": "banking_ai",
                        "source": "",
                    }
                ],
            ),
            patch(
                "app.worker.generate_draft",
                new_callable=AsyncMock,
                return_value=generated,
            ),
            patch(
                "app.worker.find_image",
                new_callable=AsyncMock,
            ) as find_image,
            patch(
                "app.worker.create_draft",
                return_value=({"id": "draft-id"}, "approval-token"),
            ) as create_draft,
        ):
            await create_selected_category_drafts()

        find_image.assert_not_awaited()
        self.assertEqual(create_draft.call_args.kwargs["image_url"], "")
        self.assertEqual(
            create_draft.call_args.kwargs["image_download_location"],
            "",
        )
        self.assertEqual(create_draft.call_args.kwargs["image_credit"], "")

    async def test_publishes_text_only_when_no_image_is_saved(self) -> None:
        now = datetime.now(LOCAL_TIMEZONE)
        draft = {
            "id": "draft-id",
            "posting_date": now.date().isoformat(),
            "content": "A useful banking insight.",
            "image_data": b"",
            "image_mime": "",
            "image_download_location": "",
            "image_credit": "",
        }

        with (
            patch("app.worker.claim_approved_drafts", return_value=[draft]),
            patch(
                "app.worker.download_image_for_post",
                new_callable=AsyncMock,
            ) as download_image,
            patch(
                "app.worker.create_post",
                new_callable=AsyncMock,
                return_value="linkedin-post-id",
            ) as create_post,
            patch("app.worker.mark_published") as mark_published,
            patch("app.worker.send_success_email"),
        ):
            await publish_approved_drafts(now)

        download_image.assert_not_awaited()
        create_post.assert_awaited_once_with(
            "A useful banking insight.",
            None,
            None,
        )
        mark_published.assert_called_once_with(
            "draft-id",
            "linkedin-post-id",
        )


if __name__ == "__main__":
    unittest.main()
