import unittest
from email.message import EmailMessage
from unittest.mock import patch

from app.email_service import (
    parse_approval_message,
    send_approval_email,
    send_category_email,
)


class ApprovalEmailTests(unittest.TestCase):
    def build_message(
        self,
        body: str,
        *,
        is_reply: bool,
        subject: str = "[DailyPublisher:AbCdEf1234567890] Review post",
    ) -> bytes:
        message = EmailMessage()
        message["From"] = "Srejon <owner@example.com>"
        message["To"] = "owner@example.com"
        message["Subject"] = subject
        message["Message-ID"] = "<reply@example.test>"
        if is_reply:
            message["In-Reply-To"] = "<draft@example.com>"
            message["References"] = "<draft@example.com>"
        message.set_content(body)
        return message.as_bytes()

    def test_sent_preview_cannot_approve_itself(self) -> None:
        message = self.build_message(
            "Approval : 1\n",
            is_reply=False,
        )

        self.assertIsNone(
            parse_approval_message(message, "owner@example.com")
        )

    def test_reply_uses_command_before_quoted_email(self) -> None:
        message = self.build_message(
            "**REJECT secret-token**\n\n"
            "On yesterday, DailyPublisher wrote:\n"
            "> APPROVE secret-token\n",
            is_reply=True,
        )

        reply = parse_approval_message(message, "owner@example.com")

        self.assertIsNotNone(reply)
        self.assertEqual(reply.action, "REJECT")
        self.assertEqual(reply.token, "secret-token")
        self.assertEqual(reply.message_id, "<reply@example.test>")

    def test_reply_parses_bold_token(self) -> None:
        message = self.build_message(
            "APPROVE **secret-token**\n",
            is_reply=True,
        )

        reply = parse_approval_message(message, "owner@example.com")

        self.assertIsNotNone(reply)
        self.assertEqual(reply.action, "APPROVE")
        self.assertEqual(reply.token, "secret-token")

    def test_reply_parses_italic_token(self) -> None:
        message = self.build_message(
            "APPROVE *secret-token*\n",
            is_reply=True,
        )

        reply = parse_approval_message(message, "owner@example.com")

        self.assertIsNotNone(reply)
        self.assertEqual(reply.action, "APPROVE")
        self.assertEqual(reply.token, "secret-token")

    def test_category_reply_parses_slug_and_source_before_quoted_email(self) -> None:
        message = self.build_message(
            "**CATEGORY research secret-token**\n"
            "SOURCE:\n"
            "https://example.test/paper\n"
            "Abstract excerpt for the paper.\n\n"
            "On yesterday, DailyPublisher wrote:\n"
            "> CATEGORY sql secret-token\n",
            is_reply=True,
            subject=(
                "[DailyPublisher:Category:AbCdEf1234567890] Choose a category"
            ),
        )

        reply = parse_approval_message(message, "owner@example.com")

        self.assertIsNotNone(reply)
        self.assertTrue(reply.is_category_selection)
        self.assertEqual(reply.category, "research")
        self.assertEqual(reply.source, "https://example.test/paper\nAbstract excerpt for the paper.")
        self.assertEqual(reply.draft_id, "AbCdEf1234567890")

    def test_numeric_category_reply_parses_optional_source_url(self) -> None:
        message = self.build_message(
            "Category : 1\n"
            "Source : https://example.test/announcement\n",
            is_reply=True,
            subject=(
                "[DailyPublisher:Category:AbCdEf1234567890] Choose a category"
            ),
        )

        reply = parse_approval_message(message, "owner@example.com")

        self.assertIsNotNone(reply)
        self.assertEqual(reply.category, "invention")
        self.assertEqual(reply.source, "https://example.test/announcement")
        self.assertIsNone(reply.token)

    def test_numeric_category_reply_can_omit_source(self) -> None:
        message = self.build_message(
            "Category : 4\n",
            is_reply=True,
            subject=(
                "[DailyPublisher:Category:AbCdEf1234567890] Choose a category"
            ),
        )

        reply = parse_approval_message(message, "owner@example.com")

        self.assertIsNotNone(reply)
        self.assertEqual(reply.category, "banking_ai")
        self.assertEqual(reply.source, "")

    def test_approval_reply_accepts_exact_numeric_commands(self) -> None:
        for value, action in (("1", "APPROVE"), ("0", "REJECT")):
            with self.subTest(value=value):
                message = self.build_message(
                    f"Approval : {value}\n",
                    is_reply=True,
                )

                reply = parse_approval_message(message, "owner@example.com")

                self.assertIsNotNone(reply)
                self.assertEqual(reply.action, action)
                self.assertIsNone(reply.token)

    def test_category_email_lists_categories_and_requires_separate_approval(self) -> None:
        request = {
            "id": "AbCdEf1234567890",
            "posting_date": "2026-12-12",
        }
        sent_messages = []
        with (
            patch(
                "app.email_service._email_settings",
                return_value=("owner@example.com", "password", "owner@example.com"),
            ),
            patch(
                "app.email_service._send_message",
                side_effect=lambda message, sender, password: sent_messages.append(
                    message
                ),
            ),
        ):
            send_category_email(request)

        body = sent_messages[0].get_body(
            preferencelist=("plain",)
        ).get_content()
        self.assertIn("Category : <number>", body)
        self.assertIn("1. Today's Invention (source required)", body)
        self.assertIn("2. Research Paper Review (source required)", body)
        self.assertNotIn("secret-token", body)
        self.assertIn("nothing is published by choosing a category", body.lower())

    def test_different_sender_cannot_approve(self) -> None:
        message = self.build_message(
            "Approval : 1\n",
            is_reply=True,
        )

        self.assertIsNone(
            parse_approval_message(message, "other@example.com")
        )

    def test_preview_hotlinks_unsplash_image_and_attributes_photographer(self) -> None:
        draft = {
            "id": "AbCdEf1234567890",
            "posting_date": "2026-12-12",
            "scheduled_at": "2026-12-12T04:00:00+00:00",
            "topic": "Testing",
            "content": "A sample post",
            "image_url": (
                "https://images.unsplash.com/photo-1"
                "?ixid=sample&fm=jpg"
            ),
            "image_alt_text": "A landscape",
            "image_credit": "Photo by Photographer on Unsplash",
            "photographer_name": "Photographer",
            "photographer_url": (
                "https://unsplash.com/@photo"
                "?utm_source=joyimage&utm_medium=referral"
            ),
            "photo_page_url": (
                "https://unsplash.com/photos/photo-1"
                "?utm_source=joyimage&utm_medium=referral"
            ),
        }
        sent_messages = []
        with (
            patch(
                "app.email_service._email_settings",
                return_value=("owner@example.com", "password", "owner@example.com"),
            ),
            patch(
                "app.email_service._send_message",
                side_effect=lambda message, sender, password: sent_messages.append(
                    message
                ),
            ),
        ):
            send_approval_email(draft)

        plain_body = sent_messages[0].get_body(
            preferencelist=("plain",)
        ).get_content()
        self.assertIn("published as soon as the worker processes", plain_body)
        self.assertIn("expire at midnight Asia/Dhaka", plain_body)
        self.assertIn("Approval : 1", plain_body)
        self.assertIn("Approval : 0", plain_body)
        self.assertNotIn("APPROVE", plain_body)
        self.assertNotIn("secret-token", plain_body)

        html_part = next(
            part
            for part in sent_messages[0].walk()
            if part.get_content_type() == "text/html"
        )
        html_body = html_part.get_content()
        self.assertIn("src=\"https://images.unsplash.com/photo-1", html_body)
        self.assertIn("utm_source=joyimage&amp;utm_medium=referral", html_body)
        self.assertIn(">Unsplash</a>", html_body)

    def test_preview_omits_image_and_credit_when_no_image_is_available(self) -> None:
        draft = {
            "id": "AbCdEf1234567890",
            "posting_date": "2026-12-12",
            "topic": "Testing",
            "content": "A text-only post",
            "image_url": "",
            "image_alt_text": "",
            "image_credit": "",
            "photographer_name": "",
            "photographer_url": "",
            "photo_page_url": "",
        }
        sent_messages = []
        with (
            patch(
                "app.email_service._email_settings",
                return_value=("owner@example.com", "password", "owner@example.com"),
            ),
            patch(
                "app.email_service._send_message",
                side_effect=lambda message, sender, password: sent_messages.append(
                    message
                ),
            ),
        ):
            send_approval_email(draft)

        plain_body = sent_messages[0].get_body(
            preferencelist=("plain",)
        ).get_content()
        html_body = next(
            part.get_content()
            for part in sent_messages[0].walk()
            if part.get_content_type() == "text/html"
        )
        self.assertIn("A text-only post", plain_body)
        self.assertNotIn("Image credit:", plain_body)
        self.assertNotIn("<img", html_body)
        self.assertNotIn("Photo by", html_body)


if __name__ == "__main__":
    unittest.main()
