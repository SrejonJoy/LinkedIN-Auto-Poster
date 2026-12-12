import json
import unittest

from app.claude_client import GeneratedDraft, _parse_draft_content


class ClaudeClientTests(unittest.TestCase):
    def setUp(self) -> None:
        self.payload = {
            "topic": "Context switching",
            "post_text": "Protect focused time for complex work.",
            "image_search_query": "software developer focused work",
        }

    def test_parses_plain_json(self) -> None:
        draft = _parse_draft_content(json.dumps(self.payload))

        self.assertEqual(draft, GeneratedDraft.model_validate(self.payload))

    def test_parses_json_in_markdown_fence(self) -> None:
        content = f"```json\n{json.dumps(self.payload, indent=2)}\n```"

        draft = _parse_draft_content(content)

        self.assertEqual(draft, GeneratedDraft.model_validate(self.payload))

    def test_rejects_empty_or_invalid_content(self) -> None:
        for content in ("", "not json", "```json\n" + json.dumps(self.payload)):
            with self.subTest(content=content), self.assertRaises(RuntimeError):
                _parse_draft_content(content)


if __name__ == "__main__":
    unittest.main()
