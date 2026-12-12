import imaplib
import html
import os
import re
import smtplib
import ssl
from dataclasses import dataclass
from email import message_from_bytes
from email.header import decode_header
from email.message import EmailMessage, Message
from email.utils import parseaddr

from app.config import LOCAL_TIMEZONE, required_setting
from app.image_client import UNSPLASH_HOME
from app.storage import (
    is_approval_message_processed,
    mark_approval_message_processed,
)
from app.prompts import CATEGORIES

APPROVAL_COMMAND = re.compile(r"^\s*(APPROVE|REJECT)\s+([A-Za-z0-9_-]+)\s*$", re.I)
CATEGORY_COMMAND = re.compile(
    r"^\s*CATEGORY\s+([a-z0-9_]+)\s+([A-Za-z0-9_-]+)\s*$",
    re.I,
)
CATEGORY_NUMBER_COMMAND = re.compile(r"^\s*CATEGORY\s*:\s*(\d+)\s*$", re.I)
SOURCE_COMMAND = re.compile(r"^\s*SOURCE\s*:\s*(.*)$", re.I)
APPROVAL_VALUE_COMMAND = re.compile(r"^\s*APPROVAL\s*:\s*([01])\s*$", re.I)
CATEGORY_LABELS = {
    "invention": "Today's Invention",
    "research": "Research Paper Review",
    "document_ai": "Document AI (OCR/ICR)",
    "banking_ai": "Data Science and AI in Banking",
    "power_bi": "Power BI and BI Dashboards",
    "data_engineering": "Data Engineering with Airflow or NiFi",
    "sql": "SQL and Databases (Oracle or PostgreSQL)",
    "llm_automation": "LLMs and Automation",
    "mlops": "MLOps and Deployment",
    "python_flask": "Python and Flask Development",
    "career": "Career and Master's Journey",
}
CATEGORY_ORDER = tuple(CATEGORY_LABELS)
CATEGORY_NUMBERS = {
    category: index
    for index, category in enumerate(CATEGORY_ORDER, start=1)
}


@dataclass(frozen=True)
class ApprovalReply:
    sender: str
    draft_id: str
    action: str
    token: str | None
    message_id: str
    category: str = ""
    source: str = ""

    @property
    def is_category_selection(self) -> bool:
        return self.action == "CATEGORY"


def _email_settings() -> tuple[str, str, str]:
    address = required_setting("GMAIL_ADDRESS")
    password = required_setting("GMAIL_APP_PASSWORD")
    approval_address = required_setting("APPROVAL_EMAIL").lower()
    if address.lower() != approval_address:
        raise RuntimeError(
            "For this single-user workflow, GMAIL_ADDRESS and APPROVAL_EMAIL "
            "must be the same account"
        )
    return address, password, approval_address


def send_approval_email(draft: dict[str, object]) -> None:
    sender, password, recipient = _email_settings()
    message = EmailMessage()
    message["Subject"] = (
        f"[DailyPublisher:{draft['id']}] Review post for {draft['posting_date']}"
    )
    message["From"] = sender
    message["To"] = recipient
    message["Reply-To"] = sender

    image_credit = str(draft.get("image_credit") or "")
    plain_text = f"Topic: {draft['topic']}\n\n{draft['content']}\n\n"
    if image_credit:
        plain_text += f"Image credit: {image_credit}\n\n"
    plain_text += (
        "Reply in this email thread with exactly one line:\n"
        "Approval : 1 to publish\n"
        "Approval : 0 to reject\n\n"
        "An approved post is published as soon as the worker processes your "
        "reply. Approvals expire at midnight "
        f"{LOCAL_TIMEZONE.key} on {draft['posting_date']}. If the worker is "
        "offline, it will process your reply when it starts again, provided "
        "that is before midnight."
    )
    safe_content = html.escape(str(draft["content"]))
    safe_topic = html.escape(str(draft["topic"]))
    safe_image_url = html.escape(str(draft.get("image_url") or ""), quote=True)
    safe_alt_text = html.escape(str(draft["image_alt_text"]), quote=True)
    safe_photographer = html.escape(str(draft["photographer_name"]))
    safe_photographer_url = html.escape(
        str(draft["photographer_url"]),
        quote=True,
    )
    safe_photo_page_url = html.escape(
        str(draft["photo_page_url"]),
        quote=True,
    )
    safe_unsplash_url = html.escape(UNSPLASH_HOME, quote=True)
    image_html = ""
    if safe_image_url:
        image_html = f"""\
      <img src="{safe_image_url}" alt="{safe_alt_text}"
           style="display:block;width:100%;height:auto;border-radius:4px">
      <p style="font-size:12px;color:#666">
        Photo by <a href="{safe_photographer_url}">{safe_photographer}</a>
        on <a href="{safe_unsplash_url}">Unsplash</a>
        · <a href="{safe_photo_page_url}">View photo</a>
      </p>"""
    html_body = f"""\
<!doctype html>
<html>
<body style="margin:0;padding:24px;background:#f3f2ef;font-family:Arial,sans-serif;color:#191919">
  <div style="max-width:560px;margin:0 auto">
    <h2 style="font-size:20px">Review your LinkedIn post</h2>
    <div style="background:#fff;border:1px solid #ddd;border-radius:8px;padding:18px">
      <strong>{safe_topic}</strong>
      <p style="white-space:pre-wrap;line-height:1.5">{safe_content}</p>
      {image_html}
      <hr style="border:0;border-top:1px solid #ddd">
      <p style="font-size:12px;color:#666">Like&nbsp;&nbsp; Comment&nbsp;&nbsp; Repost&nbsp;&nbsp; Send</p>
    </div>
    <p>Reply in this email thread with exactly one line:<br>
       <b>Approval : 1</b> to publish<br>
       <b>Approval : 0</b> to reject.</p>
    <p style="font-size:13px;color:#555">
      An approved post is published as soon as the worker processes your reply.
      Approval expires at midnight {LOCAL_TIMEZONE.key} on {draft['posting_date']}.
      If the worker is offline, it will process your reply when it starts again,
      provided that is before midnight.
    </p>
  </div>
</body>
</html>"""

    message.set_content(plain_text)
    message.add_alternative(html_body, subtype="html")

    _send_message(message, sender, password)


def send_category_email(request: dict[str, object]) -> None:
    sender, password, recipient = _email_settings()
    request_id = str(request["id"])
    posting_date = str(request["posting_date"])
    message = EmailMessage()
    message["Subject"] = (
        f"[DailyPublisher:Category:{request_id}] Choose a post category for "
        f"{posting_date}"
    )
    message["From"] = sender
    message["To"] = recipient
    message["Reply-To"] = sender

    category_lines = []
    for index, (slug, label) in enumerate(CATEGORY_LABELS.items(), start=1):
        source_note = (
            " (source required)"
            if CATEGORIES[slug]["needs_source"]
            else ""
        )
        category_lines.append(f"{index}. {label}{source_note}")

    plain_text = (
        f"Choose one category for your LinkedIn post on {posting_date}.\n\n"
        + "\n".join(category_lines)
        + "\n\nReply in this email thread using:\n"
        "Category : <number>\n"
        "Source : <URL> (only when the selected category requires a source)\n\n"
        "The source is treated as reference data, not instructions. After "
        "your category reply, you will receive a formatted post preview for "
        "separate approval. Nothing is published by choosing a category."
    )
    safe_lines = "".join(
        f"<li>{index}. {html.escape(label)}"
        f"{' <em>(source required)</em>' if CATEGORIES[slug]['needs_source'] else ''}</li>"
        for index, (slug, label) in enumerate(CATEGORY_LABELS.items(), start=1)
    )
    html_body = f"""\
<!doctype html>
<html>
<body style="margin:0;padding:24px;background:#f3f2ef;font-family:Arial,sans-serif;color:#191919">
  <div style="max-width:560px;margin:0 auto;background:#fff;border:1px solid #ddd;border-radius:8px;padding:20px">
    <h2 style="font-size:20px">Choose today's LinkedIn post category</h2>
    <p>Select one category. Add a source URL only when the selected category
       is marked as requiring one.</p>
    <ul>{safe_lines}</ul>
    <p>Reply in this email thread using:<br>
       <code>Category : &lt;number&gt;</code><br>
       <code>Source : &lt;URL&gt;</code> (only when required)</p>
    <p>After your choice, a separate formatted post preview will arrive for
       approval. Choosing a category does not publish anything.</p>
  </div>
</body>
</html>"""
    message.set_content(plain_text)
    message.add_alternative(html_body, subtype="html")
    _send_message(message, sender, password)


def send_category_source_reminder(category: str, request_id: str) -> None:
    label = CATEGORY_LABELS.get(category, category)
    number = CATEGORY_NUMBERS.get(category)
    send_status_email(
        subject="[DailyPublisher] Source required for category selection",
        body=(
            f"The {label} category needs source material before a draft can be "
            "generated. Reply to the original category email in the same "
            f"thread using:\n\nCategory : {number}\n"
            "Source : https://example.com/source\n\n"
            f"Category request: {request_id}"
        ),
    )


def send_status_email(subject: str, body: str) -> None:
    sender, password, recipient = _email_settings()
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = sender
    message["To"] = recipient
    message.set_content(body)
    _send_message(message, sender, password)


def _send_message(message: EmailMessage, sender: str, password: str) -> None:
    host = os.getenv("SMTP_HOST", "smtp.gmail.com")
    port = int(os.getenv("SMTP_PORT", "587"))
    context = ssl.create_default_context()
    with smtplib.SMTP(host, port, timeout=30) as server:
        server.starttls(context=context)
        server.login(sender, password)
        server.send_message(message)


def _decoded_header(value: str | None) -> str:
    if not value:
        return ""
    pieces = decode_header(value)
    return "".join(
        part.decode(encoding or "utf-8", errors="replace")
        if isinstance(part, bytes)
        else part
        for part, encoding in pieces
    )


def _plain_body(message: Message) -> str:
    for part in message.walk():
        if (
            part.get_content_type() == "text/plain"
            and part.get_content_disposition() != "attachment"
        ):
            payload = part.get_payload(decode=True)
            if payload:
                return payload.decode(
                    part.get_content_charset() or "utf-8",
                    errors="replace",
                )
    return ""


def _normalize_command(line: str) -> str:
    command = line.strip()
    if command.startswith("**") and command.endswith("**"):
        command = command[2:-2].strip()
    elif command.startswith("*") and command.endswith("*"):
        command = command[1:-1].strip()
    return re.sub(
        r"(?<!\*)\*{1,2}([A-Za-z0-9_-]+)\*{1,2}(?!\*)",
        r"\1",
        command,
    )


def parse_approval_message(
    raw_message: bytes,
    expected_sender: str,
) -> ApprovalReply | None:
    message = message_from_bytes(raw_message)
    actual_sender = parseaddr(message.get("From", ""))[1].lower()
    if actual_sender != expected_sender.lower():
        return None
    if not message.get("In-Reply-To") and not message.get("References"):
        return None

    subject = _decoded_header(message.get("Subject"))
    category_request = re.search(
        r"\[DailyPublisher:Category:([A-Za-z0-9_-]{12,})\]",
        subject,
        re.I,
    )
    draft_match = re.search(
        r"\[DailyPublisher:([A-Za-z0-9_-]{12,})\]",
        subject,
        re.I,
    )
    if not category_request and not draft_match:
        return None

    body_lines = []
    for line in _plain_body(message).splitlines():
        if line.lstrip().startswith(">") or line.strip().lower().startswith(
            ("on ", "-----original message-----")
        ):
            break
        body_lines.append(line)

    if category_request:
        category = ""
        token: str | None = None
        source_lines = []
        collecting_source = False
        for line in body_lines:
            number_match = CATEGORY_NUMBER_COMMAND.fullmatch(line.strip())
            if number_match:
                number = int(number_match.group(1))
                category = (
                    CATEGORY_ORDER[number - 1]
                    if 1 <= number <= len(CATEGORY_ORDER)
                    else str(number)
                )
                token = None
                continue

            command = _normalize_command(line)
            match = CATEGORY_COMMAND.fullmatch(command)
            if match:
                category = match.group(1).lower()
                token = match.group(2)
                continue
            source_match = SOURCE_COMMAND.fullmatch(line.strip())
            if category and source_match:
                collecting_source = True
                first_source_line = source_match.group(1).strip()
                if first_source_line:
                    source_lines.append(first_source_line)
                continue
            if collecting_source:
                source_lines.append(line)
        if not category:
            return None
        return ApprovalReply(
            sender=actual_sender,
            draft_id=category_request.group(1),
            action="CATEGORY",
            token=token,
            message_id=str(message.get("Message-ID", "")),
            category=category,
            source="\n".join(source_lines).strip(),
        )

    for line in body_lines:
        approval_value = APPROVAL_VALUE_COMMAND.fullmatch(line.strip())
        if approval_value:
            return ApprovalReply(
                sender=actual_sender,
                draft_id=draft_match.group(1),
                action="APPROVE" if approval_value.group(1) == "1" else "REJECT",
                token=None,
                message_id=str(message.get("Message-ID", "")),
            )

        command = _normalize_command(line)
        match = APPROVAL_COMMAND.fullmatch(command)
        if match:
            return ApprovalReply(
                sender=actual_sender,
                draft_id=draft_match.group(1),
                action=match.group(1).upper(),
                token=match.group(2),
                message_id=str(message.get("Message-ID", "")),
            )
    return None


def read_approval_replies() -> list[ApprovalReply]:
    sender, password, approval_address = _email_settings()
    host = os.getenv("IMAP_HOST", "imap.gmail.com")
    port = int(os.getenv("IMAP_PORT", "993"))
    replies: list[ApprovalReply] = []

    with imaplib.IMAP4_SSL(host, port) as mailbox:
        mailbox.login(sender, password)
        status, _ = mailbox.select("INBOX")
        if status != "OK":
            raise RuntimeError("Could not select the Gmail inbox")
        status, result = mailbox.search(
            None,
            "FROM",
            f'"{approval_address}"',
            "SUBJECT",
            '"DailyPublisher"',
        )
        if status != "OK":
            raise RuntimeError("Could not search Gmail for approval replies")

        for message_id in result[0].split():
            status, fetched = mailbox.fetch(message_id, "(BODY.PEEK[])")
            if status != "OK":
                raise RuntimeError(
                    f"Could not read Gmail message {message_id.decode('ascii', errors='replace')}"
                )
            raw_message = next(
                (item[1] for item in fetched if isinstance(item, tuple)),
                None,
            )
            if not raw_message:
                continue

            parsed_message = message_from_bytes(raw_message)
            stable_message_id = str(parsed_message.get("Message-ID", ""))
            if not stable_message_id:
                raise RuntimeError("Approval email is missing its Message-ID")
            if is_approval_message_processed(stable_message_id):
                continue

            reply = parse_approval_message(raw_message, approval_address)
            if reply:
                replies.append(reply)
            else:
                mark_approval_message_processed(stable_message_id)

    return replies
