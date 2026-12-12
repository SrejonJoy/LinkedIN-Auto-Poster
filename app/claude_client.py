import json
import os
import re

import httpx
from pydantic import BaseModel, Field, ValidationError

from app.config import required_setting


class GeneratedDraft(BaseModel):
    topic: str = Field(min_length=1, max_length=160)
    post_text: str = Field(min_length=1, max_length=2600)
    image_search_query: str = Field(min_length=1, max_length=200)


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
        return GeneratedDraft.model_validate(data)
    except (json.JSONDecodeError, ValidationError) as error:
        raise RuntimeError(
            "OmniRoute returned draft content that was not valid "
            "LinkedIn draft JSON"
        ) from error


async def generate_draft(posting_date: str) -> GeneratedDraft:
    base_url = required_setting("CLAUDE_BASE_URL").rstrip("/")
    model = required_setting("CLAUDE_MODEL")
    api_key = os.getenv("CLAUDE_API_KEY", "").strip()

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    request_body = {
        "model": model,
        "temperature": 0.7,
        "messages": [
            {
                "role": "system",
                "content": (
                    "Write one useful, professional LinkedIn post. Do not "
                    "invent personal experiences, credentials, statistics, "
                    "or citations. Return only JSON with topic, post_text, "
                    "and image_search_query. Keep post_text within 2600 "
                    "characters and make the image query suitable for a "
                    "royalty-free stock photo."
                ),
            },
            {
                "role": "user",
                "content": (
                    f"Create a fresh post for {posting_date}. Choose a "
                    "practical technology, software engineering, or "
                    "professional learning topic."
                ),
            },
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

    return _parse_draft_content(content)
