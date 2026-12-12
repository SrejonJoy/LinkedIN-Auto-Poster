import unittest
from email.message import EmailMessage
from unittest.mock import patch

from app.email_service import parse_approval_message, send_approval_email


class ApprovalEmailTests(unittest.TestCase):
    def build_message(self, body: str, *, is_reply: bool) -> bytes:
        message = EmailMessage()
        message["From"] = "Srejon <owner@example.com>"
        message["To"] = "owner@example.com"
        message["Subject"] = "[DailyPublisher:AbCdEf1234567890] Review post"
        message["Message-ID"] = "<reply@example.test>"
        if is_reply:
            message["In-Reply-To"] = "<draft@example.com>"
            message["References"] = "<draft@example.com>"
        message.set_content(body)
        return message.as_bytes()

    def test_sent_preview_cannot_approve_itself(self) -> None:
        message = self.build_message(
            "Reply with exactly one line:\nAPPROVE secret-token\n"
            "or REJECT secret-token\n",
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

    def test_different_sender_cannot_approve(self) -> None:
        message = self.build_message(
            "APPROVE secret-token\n",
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
            send_approval_email(draft, "secret-token")

        plain_body = sent_messages[0].get_body(
            preferencelist=("plain",)
        ).get_content()
        self.assertIn("published as soon as the worker processes", plain_body)
        self.assertIn("expire at midnight Asia/Dhaka", plain_body)

        html_part = next(
            part
            for part in sent_messages[0].walk()
            if part.get_content_type() == "text/html"
        )
        html_body = html_part.get_content()
        self.assertIn("src=\"https://images.unsplash.com/photo-1", html_body)
        self.assertIn("utm_source=joyimage&amp;utm_medium=referral", html_body)
        self.assertIn(">Unsplash</a>", html_body)


if __name__ == "__main__":
    unittest.main()
