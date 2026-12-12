import asyncio
from datetime import datetime

from app.config import LOCAL_TIMEZONE
from app.storage import (
    expire_unpublished_drafts,
    get_draft_for_date,
    initialize_database,
)
from app.worker import create_todays_draft, deliver_pending_approval_emails, logger


async def send_test_draft() -> None:
    initialize_database()
    now = datetime.now(LOCAL_TIMEZONE)
    expire_unpublished_drafts(now)
    posting_date = now.date().isoformat()
    existing = get_draft_for_date(posting_date)
    if existing and existing["status"] != "EXPIRED":
        raise RuntimeError(
            "A test email can only replace an expired draft for today"
        )

    await create_todays_draft(now, force=True)
    draft = get_draft_for_date(posting_date)
    if draft is None or draft["status"] != "PENDING_APPROVAL":
        raise RuntimeError("The test draft was not created")

    await deliver_pending_approval_emails()
    draft = get_draft_for_date(posting_date)
    if draft is None or not draft["email_sent_at"]:
        raise RuntimeError("The test approval email was not sent")
    logger.info(
        "Test approval email sent for draft %s; approval expires at midnight %s",
        draft["id"],
        LOCAL_TIMEZONE.key,
    )


if __name__ == "__main__":
    asyncio.run(send_test_draft())
