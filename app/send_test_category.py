import asyncio
from datetime import datetime

from app.config import LOCAL_TIMEZONE
from app.storage import (
    create_category_request,
    expire_unpublished_drafts,
    get_category_request_for_date,
    initialize_database,
)
from app.worker import deliver_pending_category_emails, logger


async def send_test_category() -> None:
    initialize_database()
    now = datetime.now(LOCAL_TIMEZONE)
    expire_unpublished_drafts(now)
    posting_date = now.date().isoformat()
    if get_category_request_for_date(posting_date):
        raise RuntimeError(
            "A category workflow already exists for today; refusing to send "
            "a duplicate selection email"
        )

    created = create_category_request(posting_date)
    if created is None:
        raise RuntimeError("Could not create today's category request")

    await deliver_pending_category_emails()
    request = get_category_request_for_date(posting_date)
    if request is None or not request["email_sent_at"]:
        raise RuntimeError("The category selection email was not sent")
    logger.info(
        "Test category email sent for request %s; awaiting your selection",
        request["id"],
    )


if __name__ == "__main__":
    asyncio.run(send_test_category())
