import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from app.draft_generator import _parse_draft_content, generate_draft
from app.prompts import CATEGORIES, SYSTEM_PROMPT


class DraftGeneratorTests(unittest.IsolatedAsyncioTestCase):
    def test_allows_missing_or_empty_image_search_query(self) -> None:
        for image_field in ('"image_search_query":""', '"image_search_query":null', ""):
            with self.subTest(image_field=image_field):
                image_entry = f",{image_field}" if image_field else ""
                draft = _parse_draft_content(
                    '{"topic":"Practical SQL",'
                    '"post_text":"Use a transaction for related updates."'
                    f"{image_entry}}}"
                )

                self.assertFalse(draft.image_search_query)

    def test_repairs_unescaped_quotes_inside_generated_post_text(self) -> None:
        content = r'''```json
{"topic":"Banking AI","post_text":"Ask "I don't know" when uncertain","image_search_query":"banking AI"}
```'''

        draft = _parse_draft_content(content)

        self.assertEqual(
            draft.post_text,
            "Ask \"I don't know\" when uncertain",
        )

    async def test_source_required_category_fails_without_source(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "needs source text"):
            await generate_draft("2026-12-12", "research")

    async def test_uses_category_prompt_and_linkedin_markdown_format(self) -> None:
        response = MagicMock()
        response.raise_for_status.return_value = None
        response.json.return_value = {
            "choices": [
                {
                    "message": {
                        "content": (
                            '{"topic":"Practical SQL",'
                            '"post_text":"## A useful SQL tip\\n\\nUse **indexes**.",'
                            '"image_search_query":"database query plan"}'
                        )
                    },
                    "finish_reason": "stop",
                }
            ]
        }
        client = AsyncMock()
        client.post.return_value = response
        client_context = AsyncMock()
        client_context.__aenter__.return_value = client
        client_context.__aexit__.return_value = False

        with (
            patch("app.draft_generator.httpx.AsyncClient", return_value=client_context),
            patch.dict(
                "os.environ",
                {
                    "CLAUDE_BASE_URL": "http://omniroute:20128",
                    "CLAUDE_MODEL": "test-model",
                },
            ),
        ):
            draft = await generate_draft("2026-12-12", "sql")

        request_body = client.post.call_args.kwargs["json"]
        self.assertEqual(
            request_body["response_format"],
            {"type": "json_object"},
        )
        self.assertEqual(
            request_body["messages"][0]["content"],
            SYSTEM_PROMPT,
        )
        self.assertIn(
            CATEGORIES["sql"]["prompt"],
            request_body["messages"][1]["content"],
        )
        self.assertTrue(draft.post_text.startswith("𝗔 𝘂𝘀𝗲𝗳𝘂𝗹 𝗦𝗤𝗟 𝘁𝗶𝗽"))
        self.assertIn("𝗶𝗻𝗱𝗲𝘅𝗲𝘀", draft.post_text)


if __name__ == "__main__":
    unittest.main()
