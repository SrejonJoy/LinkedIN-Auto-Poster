import asyncio
import logging
import os
from datetime import datetime

from dotenv import load_dotenv

from app.claude_client import generate_draft
from app.config import (
    LOCAL_TIMEZONE,
    POSTING_HOUR,
    POSTING_MINUTE,
    WORKER_POLL_SECONDS,
    required_setting,
)
from app.email_service import read_approval_replies, send_approval_email
from app.image_client import download_image_for_post, find_image
from app.linkedin_client import create_post
from app.storage import (
    apply_approval,
    claim_approved_drafts,
    create_draft,
    expire_unpublished_drafts,
    get_draft_for_date,
    initialize_database,
    mark_approval_message_processed,
    mark_email_sent,
    mark_failed,
    mark_published,
    pending_email_drafts,
)

load_dotenv()
logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("dailypublisher.worker")


def _posting_time(now: datetime) -> datetime:
    return now.replace(
        hour=POSTING_HOUR,
        minute=POSTING_MINUTE,
        second=0,
        microsecond=0,
    )


async def process_approval_replies() -> None:
    replies = await asyncio.to_thread(read_approval_replies)
    approver = required_setting("APPROVAL_EMAIL").lower()
    for reply in replies:
        if reply.sender.lower() != approver:
            logger.warning("Ignoring approval reply from unapproved sender")
            continue
        applied = apply_approval(
            reply.draft_id,
            reply.token,
            approve=reply.action == "APPROVE",
        )
        mark_approval_message_processed(reply.message_id)
        if applied:
            logger.info(
                "Draft %s was %s",
                reply.draft_id,
                "approved" if reply.action == "APPROVE" else "rejected",
            )
            if reply.action == "REJECT":
                await asyncio.to_thread(
                    send_rejection_email,
                    reply.draft_id,
                )
        else:
            logger.warning(
                "Ignoring invalid, expired, or already processed reply "
                "for draft %s",
                reply.draft_id,
            )


async def deliver_pending_approval_emails() -> None:
    for draft in pending_email_drafts():
        try:
            await asyncio.to_thread(
                send_approval_email,
                draft,
                draft["approval_token"],
            )
        except Exception:
            logger.exception("Could not send approval email for draft %s", draft["id"])
            continue
        mark_email_sent(str(draft["id"]))
        logger.info("Approval email sent for draft %s", draft["id"])


async def create_todays_draft(now: datetime, *, force: bool = False) -> None:
    scheduled_at = _posting_time(now)
    if not force and now < scheduled_at:
        return

    posting_date = now.date().isoformat()
    existing = get_draft_for_date(posting_date)
    if existing and not (force and existing["status"] == "EXPIRED"):
        return

    generated = await generate_draft(posting_date)
    image = await find_image(generated.image_search_query)
    created = create_draft(
        posting_date=posting_date,
        scheduled_at=scheduled_at,
        topic=generated.topic,
        content=generated.post_text,
        image_url=image.url,
        image_download_location=image.download_location,
        image_data=b"",
        image_mime="",
        image_credit=image.credit,
        photographer_name=image.photographer_name,
        photographer_url=image.photographer_url,
        photo_page_url=image.photo_page_url,
        image_alt_text=image.alt_text,
        reissue_expired=force,
    )
    if created:
        logger.info("Created approval draft %s for %s", created[0]["id"], posting_date)


async def publish_approved_drafts(now: datetime) -> None:
    for draft in claim_approved_drafts(now):
        try:
            image_data = bytes(draft["image_data"])
            image_mime = str(draft["image_mime"])
            if not image_data:
                image_data, image_mime = await download_image_for_post(
                    str(draft["image_download_location"])
                )
            post_text = (
                f"{str(draft['content']).rstrip()}\n\n"
                f"{draft['image_credit']}"
            )
            if len(post_text) > 3000:
                raise RuntimeError(
                    "Draft plus Unsplash attribution exceeds LinkedIn's "
                    "3000-character limit"
                )
            post_id = await create_post(
                post_text,
                image_data,
                image_mime,
            )
        except Exception as error:
            detail = getattr(error, "detail", str(error))
            mark_failed(str(draft["id"]), str(detail))
            logger.exception("Publishing draft %s failed", draft["id"])
            try:
                await asyncio.to_thread(
                    send_failure_email,
                    draft,
                    str(detail),
                )
            except Exception:
                logger.exception(
                    "Could not send failure email for draft %s",
                    draft["id"],
                )
            continue
        mark_published(str(draft["id"]), post_id)
        logger.info(
            "Published approved draft %s as LinkedIn post %s",
            draft["id"],
            post_id,
        )
        try:
            await asyncio.to_thread(send_success_email, draft, post_id)
        except Exception:
            logger.exception(
                "Post %s succeeded but its confirmation email failed",
                draft["id"],
            )


def send_failure_email(draft: dict[str, object], error: str) -> None:
    from app.email_service import send_status_email

    send_status_email(
        subject=f"[DailyPublisher] Post failed: {draft['posting_date']}",
        body=(
            f"The approved post for {draft['posting_date']} could not be "
            f"published.\n\nError:\n{error}"
        ),
    )


def send_success_email(
    draft: dict[str, object],
    post_id: str | None,
) -> None:
    from app.email_service import send_status_email

    send_status_email(
        subject=f"[DailyPublisher] Post published: {draft['posting_date']}",
        body=(
            f"Your approved LinkedIn post for {draft['posting_date']} "
            f"was published.\nPost ID: {post_id or 'not returned'}"
        ),
    )


def send_rejection_email(draft_id: str) -> None:
    from app.email_service import send_status_email

    send_status_email(
        subject="[DailyPublisher] Draft rejected",
        body=f"Draft {draft_id} was rejected and will not be published.",
    )


async def run_once() -> None:
    now = datetime.now(LOCAL_TIMEZONE)
    await process_approval_replies()
    expire_unpublished_drafts(now)
    await publish_approved_drafts(now)
    await create_todays_draft(now)
    await deliver_pending_approval_emails()


async def run_forever() -> None:
    initialize_database()
    required_setting("CLAUDE_BASE_URL")
    required_setting("CLAUDE_MODEL")
    required_setting("UNSPLASH_ACCESS_KEY")
    required_setting("GMAIL_ADDRESS")
    required_setting("GMAIL_APP_PASSWORD")
    required_setting("APPROVAL_EMAIL")
    required_setting("LINKEDIN_CLIENT_ID")
    required_setting("LINKEDIN_CLIENT_SECRET")
    required_setting("LINKEDIN_REDIRECT_URI")
    logger.info(
        "Worker started; daily posting time is %02d:%02d %s",
        POSTING_HOUR,
        POSTING_MINUTE,
        LOCAL_TIMEZONE.key,
    )
    while True:
        try:
            await run_once()
        except Exception:
            logger.exception("Workflow cycle failed; it will retry")
        await asyncio.sleep(WORKER_POLL_SECONDS)


if __name__ == "__main__":
    asyncio.run(run_forever())
