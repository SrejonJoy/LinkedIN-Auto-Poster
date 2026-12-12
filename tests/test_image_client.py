import unittest
from unittest.mock import patch

from app import image_client


class FakeResponse:
    def __init__(self, *, payload=None, content=b"", headers=None):
        self.payload = payload or {}
        self.content = content
        self.headers = headers or {}

    def raise_for_status(self) -> None:
        return None

    def json(self):
        return self.payload


class FakeAsyncClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_value, traceback):
        return None

    async def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.responses.pop(0)


class UnsplashImageTests(unittest.IsolatedAsyncioTestCase):
    async def test_search_keeps_hotlink_and_adds_attribution_links(self) -> None:
        image_url = "https://images.unsplash.com/photo-1?ixid=source-id"
        client = FakeAsyncClient(
            [
                FakeResponse(
                    payload={
                        "results": [
                            {
                                "urls": {"regular": image_url},
                                "links": {
                                    "html": "https://unsplash.com/photos/photo-1",
                                    "download_location": (
                                        "https://api.unsplash.com/photos/"
                                        "photo-1/download"
                                    ),
                                },
                                "user": {
                                    "name": "Photographer",
                                    "links": {
                                        "html": "https://unsplash.com/@photo"
                                    },
                                },
                                "alt_description": "A landscape",
                            }
                        ]
                    }
                )
            ]
        )

        with (
            patch.object(image_client, "required_setting", return_value="access"),
            patch.object(image_client.httpx, "AsyncClient", return_value=client),
        ):
            photo = await image_client.find_image("software engineering")

        self.assertEqual(photo.url, image_url)
        self.assertIn("utm_source=joyimage", photo.photographer_url)
        self.assertIn("utm_medium=referral", photo.photo_page_url)
        self.assertIn("ixid=source-id", photo.url)
        self.assertEqual(
            client.calls[0][1]["headers"]["Authorization"],
            "Client-ID access",
        )

    async def test_download_event_precedes_image_fetch(self) -> None:
        tracking_url = "https://api.unsplash.com/photos/photo-1/download"
        download_url = "https://images.unsplash.com/photo-1?dl=photo-1"
        client = FakeAsyncClient(
            [
                FakeResponse(payload={"url": download_url}),
                FakeResponse(
                    content=b"jpeg-image",
                    headers={"content-type": "image/jpeg"},
                ),
            ]
        )

        with (
            patch.object(image_client, "required_setting", return_value="access"),
            patch.object(image_client.httpx, "AsyncClient", return_value=client),
        ):
            data, mime_type = await image_client.download_image_for_post(
                tracking_url
            )

        self.assertEqual(data, b"jpeg-image")
        self.assertEqual(mime_type, "image/jpeg")
        self.assertEqual(
            [call[0] for call in client.calls],
            [tracking_url, download_url],
        )


if __name__ == "__main__":
    unittest.main()
