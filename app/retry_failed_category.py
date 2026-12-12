import argparse

from app.storage import initialize_database, retry_failed_category_request


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Retry today's failed category draft generation."
    )
    parser.add_argument("request_id", help="Request ID from the category email")
    request_id = parser.parse_args().request_id

    initialize_database()
    if not retry_failed_category_request(request_id):
        raise RuntimeError(
            "Retry refused: request must be today's FAILED category selection "
            "with no draft already created"
        )
    print("Category generation re-queued. The running worker will retry shortly.")


if __name__ == "__main__":
    main()
