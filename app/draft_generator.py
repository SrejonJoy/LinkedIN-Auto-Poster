import json
import os
import re
from datetime import date

import httpx
from pydantic import BaseModel, Field, ValidationError

from app.config import required_setting
from app.linkedin_format import render_markdown
from app.prompts import CATEGORIES, SYSTEM_PROMPT, categories_for


class GeneratedDraft(BaseModel):
    topic: str = Field(min_length=1, max_length=160)
    post_text: str = Field(min_length=1, max_length=2600)
    image_search_query: str | None = Field(default=None, max_length=200)


def _is_json_string_terminator(text: str, quote_index: int) -> bool:
    index = quote_index + 1
    while index < len(text) and text[index].isspace():
        index += 1
    if index == len(text) or text[index] in ":}]":
        return True
    if text[index] != ",":
        return False

    index += 1
    while index < len(text) and text[index].isspace():
        index += 1
    if index >= len(text) or text[index] != '"':
        return False

    index += 1
    escaped = False
    while index < len(text):
        char = text[index]
        if escaped:
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == '"':
            index += 1
            while index < len(text) and text[index].isspace():
                index += 1
            return index < len(text) and text[index] == ":"
        index += 1
    return False


def _escape_unescaped_json_quotes(text: str) -> str:
    repaired = []
    in_string = False
    escaped = False
    for index, char in enumerate(text):
        if not in_string:
            repaired.append(char)
            if char == '"':
                in_string = True
            continue
        if escaped:
            repaired.append(char)
            escaped = False
        elif char == "\\":
            repaired.append(char)
            escaped = True
        elif char == '"':
            if _is_json_string_terminator(text, index):
                repaired.append(char)
                in_string = False
            else:
                repaired.append('\\"')
        else:
            repaired.append(char)
    return "".join(repaired)


def _parse_draft_content(content: object) -> GeneratedDraft:
    if not isinstance(content, str) or not content.strip():
        raise RuntimeError("OmniRoute returned empty draft content")

    normalized = content.strip()
    if normalized.startswith("```"):
        match = re.fullmatch(
            r"```(?:json)?\s*(.*?)\s*```",
            normalized,
            flags=re.IGNORECASE | re.DOTALL,
        )
        if not match:
            raise RuntimeError("OmniRoute returned an incomplete JSON code fence")
        normalized = match.group(1).strip()

    try:
        data = json.loads(normalized)
    except json.JSONDecodeError as original_error:
        try:
            data = json.loads(_escape_unescaped_json_quotes(normalized))
        except json.JSONDecodeError as error:
            raise RuntimeError(
                "OmniRoute returned draft content that was not valid "
                "LinkedIn draft JSON"
            ) from error

    try:
        return GeneratedDraft.model_validate(data)
    except ValidationError as error:
        raise RuntimeError(
            "OmniRoute returned draft content that was not valid "
            "LinkedIn draft JSON"
        ) from error


async def generate_draft(
    posting_date: str,
    category: str | None = None,
    source: str = "",
    allowed_mentions: list[str] | None = None,
    recent_topics: list[str] | None = None,
) -> GeneratedDraft:
    """posting_date is YYYY-MM-DD. source is news, a paper or your notes."""
    if category is None:
        category = categories_for(date.fromisoformat(posting_date))[1]
    spec = CATEGORIES[category]
    if spec["needs_source"] and not source.strip():
        raise RuntimeError(f"Category '{category}' needs source text")

    user_prompt = "\n\n".join(
        [
            spec["prompt"],
            f"Posting date: {posting_date}",
            "ALLOWED MENTIONS: " + (", ".join(allowed_mentions or []) or "none"),
            "Do not repeat these recent topics: "
            + ("; ".join(recent_topics or []) or "none"),
            f"SOURCE / NOTES:\n<source>\n{source.strip() or 'none'}\n</source>",
        ]
    )

    base_url = required_setting("CLAUDE_BASE_URL").rstrip("/")
    model = required_setting("CLAUDE_MODEL")
    api_key = os.getenv("CLAUDE_API_KEY", "").strip()

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    request_body = {
        "model": model,
        "temperature": 0.7,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
    }

    async with httpx.AsyncClient(timeout=90) as client:
        response = await client.post(
            f"{base_url}/v1/chat/completions",
            headers=headers,
            json=request_body,
        )
        response.raise_for_status()

    try:
        response_json = response.json()
        content = response_json["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError) as error:
        raise RuntimeError(
            "OmniRoute returned a response without a chat completion choice"
        ) from error

    draft = _parse_draft_content(content)
    if draft.topic.strip().upper() == "SKIP":
        raise RuntimeError(f"No suitable source for category '{category}'")
    draft.post_text = render_markdown(draft.post_text)
    return draft
