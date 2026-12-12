import asyncio
import logging
import os
from datetime import datetime

from dotenv import load_dotenv

from app.draft_generator import generate_draft
from app.config import (
    LOCAL_TIMEZONE,
    POSTING_HOUR,
    POSTING_MINUTE,
    WORKER_POLL_SECONDS,
    required_setting,
)
from app.email_service import (
    CATEGORY_LABELS,
    read_approval_replies,
    send_approval_email,
    send_category_email,
    send_category_source_reminder,
    send_status_email,
)
from app.image_client import download_image_for_post, find_image
from app.linkedin_client import create_post
from app.prompts import CATEGORIES
from app.storage import (
    apply_category_selection,
    apply_approval,
    claim_approved_drafts,
    create_category_request,
    create_draft,
    expire_unpublished_drafts,
    get_category_request_for_date,
    initialize_database,
    mark_category_email_sent,
    mark_category_request_failed,
    mark_approval_message_processed,
    mark_email_sent,
    mark_failed,
    mark_published,
    pending_category_emails,
    pending_email_drafts,
    selected_category_requests,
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
        if reply.is_category_selection:
            category_spec = CATEGORIES.get(reply.category)
            if category_spec is None:
                await asyncio.to_thread(
                    send_status_email,
                    "[DailyPublisher] Unknown category",
                    "That category was not recognized. Reply to the category "
                    "email using one of the listed category slugs.",
                )
                mark_approval_message_processed(reply.message_id)
                continue
            if category_spec["needs_source"] and not reply.source.strip():
                await asyncio.to_thread(
                    send_category_source_reminder,
                    reply.category,
                    reply.draft_id,
                )
                mark_approval_message_processed(reply.message_id)
                continue
            selected = apply_category_selection(
                reply.draft_id,
                reply.token,
                reply.category,
                reply.source,
            )
            mark_approval_message_processed(reply.message_id)
            if selected:
                logger.info(
                    "Category %s selected for request %s",
                    reply.category,
                    reply.draft_id,
                )
            else:
                logger.warning(
                    "Ignoring invalid, expired, or already processed category "
                    "selection for request %s",
                    reply.draft_id,
                )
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
            )
        except Exception:
            logger.exception("Could not send approval email for draft %s", draft["id"])
            continue
        mark_email_sent(str(draft["id"]))
        logger.info("Approval email sent for draft %s", draft["id"])


async def deliver_pending_category_emails() -> None:
    for request in pending_category_emails():
        try:
            await asyncio.to_thread(
                send_category_email,
                request,
            )
        except Exception:
            logger.exception(
                "Could not send category email for request %s",
                request["id"],
            )
            continue
        mark_category_email_sent(str(request["id"]))
        logger.info("Category email sent for request %s", request["id"])


async def create_category_request_for_today(now: datetime) -> None:
    scheduled_at = _posting_time(now)
    if now < scheduled_at:
        return
    posting_date = now.date().isoformat()
    if get_category_request_for_date(posting_date):
        return
    created = create_category_request(posting_date)
    if created:
        logger.info(
            "Created category selection request %s for %s",
            created[0]["id"],
            posting_date,
        )


async def create_selected_category_drafts() -> None:
    for request in selected_category_requests():
        category = str(request["category"])
        try:
            generated = await generate_draft(
                str(request["posting_date"]),
                category,
                str(request["source"]),
            )
            image = None
            if (
                generated.image_search_query
                and generated.image_search_query.strip()
            ):
                image = await find_image(generated.image_search_query)
            created = create_draft(
                posting_date=str(request["posting_date"]),
                scheduled_at=_posting_time(
                    datetime.fromisoformat(
                        str(request["posting_date"])
                    ).replace(tzinfo=LOCAL_TIMEZONE)
                ),
                topic=generated.topic,
                content=generated.post_text,
                image_url=image.url if image else "",
                image_download_location=(
                    image.download_location if image else ""
                ),
                image_data=b"",
                image_mime="",
                image_credit=image.credit if image else "",
                photographer_name=image.photographer_name if image else "",
                photographer_url=image.photographer_url if image else "",
                photo_page_url=image.photo_page_url if image else "",
                image_alt_text=image.alt_text if image else "",
                category_request_id=str(request["id"]),
            )
            if not created:
                raise RuntimeError("The category draft could not be saved")
        except Exception as error:
            mark_category_request_failed(str(request["id"]), str(error))
            logger.exception(
                "Could not generate draft for category request %s",
                request["id"],
            )
            try:
                await asyncio.to_thread(
                    send_status_email,
                    "[DailyPublisher] Could not generate category draft",
                    (
                        f"DailyPublisher could not create the "
                        f"{CATEGORY_LABELS.get(category, category)} draft.\n\n"
                        "No LinkedIn post was published. Check the worker logs "
                        "and start a new category workflow when ready."
                    ),
                )
            except Exception:
                logger.exception(
                    "Could not send generation failure email for request %s",
                    request["id"],
                )
            continue
        logger.info(
            "Created approval draft %s for category %s",
            created[0]["id"],
            category,
        )


async def publish_approved_drafts(now: datetime) -> None:
    for draft in claim_approved_drafts(now):
        try:
            image_data = bytes(draft["image_data"]) or None
            image_mime = str(draft["image_mime"]) if image_data else None
            if image_data is None and draft["image_download_location"]:
                image_data, image_mime = await download_image_for_post(
                    str(draft["image_download_location"])
                )
            post_text = str(draft["content"]).rstrip()
            if draft["image_credit"]:
                post_text += f"\n\n{draft['image_credit']}"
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
    await create_category_request_for_today(now)
    await create_selected_category_drafts()
    await deliver_pending_category_emails()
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
