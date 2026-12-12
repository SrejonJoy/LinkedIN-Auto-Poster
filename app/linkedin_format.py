"""LinkedIn does not render markdown, and its Posts API needs escaping."""

import re

_RESERVED = re.compile(r"([\\|{}@\[\]()<>#*_~])")


def _bold(text: str) -> str:
    """Turn ASCII letters and digits into Unicode sans-serif bold."""
    out = []
    for char in text:
        if "A" <= char <= "Z":
            out.append(chr(0x1D5D4 + ord(char) - ord("A")))
        elif "a" <= char <= "z":
            out.append(chr(0x1D5EE + ord(char) - ord("a")))
        elif "0" <= char <= "9":
            out.append(chr(0x1D7EC + ord(char) - ord("0")))
        else:
            out.append(char)
    return "".join(out)


def render_markdown(text: str) -> str:
    """Use on the draft, so the email preview matches the real post."""
    text = re.sub(
        r"^##[ \t]+(.+)$",
        lambda m: _bold(m.group(1).replace("**", "")),
        text,
        flags=re.MULTILINE,
    )
    return re.sub(r"\*\*(.+?)\*\*", lambda m: _bold(m.group(1)), text)


def to_little_text(text: str, mentions: dict[str, str]) -> str:
    """Use just before publishing to /rest/posts.

    mentions maps the exact LinkedIn name to its URN.
    """
    parts = [r"#[A-Za-z0-9]+"]
    names = sorted((n for n, urn in mentions.items() if urn), key=len, reverse=True)
    if names:
        parts.insert(0, r"(?<![\w#])(?:" + "|".join(map(re.escape, names)) + r")(?!\w)")

    def escape(chunk: str) -> str:
        return _RESERVED.sub(r"\\\1", chunk)

    result, last, used = [], 0, set()
    for match in re.finditer("|".join(parts), text):
        token = match.group()
        result.append(escape(text[last:match.start()]))
        if token.startswith("#"):
            result.append(token)
        elif token not in used:
            result.append(f"@[{token}]({mentions[token]})")
            used.add(token)
        else:
            result.append(escape(token))
        last = match.end()
    result.append(escape(text[last:]))
    return "".join(result)
