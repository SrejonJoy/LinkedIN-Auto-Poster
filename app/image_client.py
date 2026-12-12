from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx

from app.config import MAX_IMAGE_BYTES, required_setting

UNSPLASH_API = "https://api.unsplash.com"
UNSPLASH_HOME = "https://unsplash.com/?utm_source=joyimage&utm_medium=referral"


@dataclass(frozen=True)
class ImageAsset:
    url: str
    download_location: str
    photographer_name: str
    photographer_url: str
    photo_page_url: str
    alt_text: str
    credit: str


def _validate_url(url: str, allowed_hosts: set[str]) -> None:
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname not in allowed_hosts:
        raise RuntimeError("Unsplash returned an unexpected URL")


def _with_attribution_parameters(url: str) -> str:
    _validate_url(url, {"unsplash.com", "www.unsplash.com"})
    parsed = urlsplit(url)
    query = [
        (key, value)
        for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        if key not in {"utm_source", "utm_medium"}
    ]
    query.extend(
        [
            ("utm_source", "joyimage"),
            ("utm_medium", "referral"),
        ]
    )
    return urlunsplit(
        (parsed.scheme, parsed.netloc, parsed.path, urlencode(query), parsed.fragment)
    )


async def find_image(query: str) -> ImageAsset:
    access_key = required_setting("UNSPLASH_ACCESS_KEY")
    async with httpx.AsyncClient(timeout=45) as client:
        response = await client.get(
            f"{UNSPLASH_API}/search/photos",
            headers={
                "Authorization": f"Client-ID {access_key}",
                "Accept-Version": "v1",
            },
            params={
                "query": query,
                "per_page": 1,
                "orientation": "landscape",
                "content_filter": "high",
            },
        )
        response.raise_for_status()

    photos = response.json().get("results", [])
    if not photos:
        raise RuntimeError(f"Unsplash returned no images for query: {query}")

    photo = photos[0]
    urls = photo["urls"]
    links = photo["links"]
    photographer = photo["user"]
    image_url = urls["regular"]
    download_location = links["download_location"]
    photographer_url = _with_attribution_parameters(
        photographer["links"]["html"]
    )
    photo_page_url = _with_attribution_parameters(links["html"])
    _validate_url(image_url, {"images.unsplash.com"})
    _validate_url(download_location, {"api.unsplash.com"})

    photographer_name = photographer["name"]
    credit = (
        f"Photo by {photographer_name} ({photographer_url}) on Unsplash "
        f"({UNSPLASH_HOME}); photo: {photo_page_url}"
    )
    return ImageAsset(
        url=image_url,
        download_location=download_location,
        photographer_name=photographer_name,
        photographer_url=photographer_url,
        photo_page_url=photo_page_url,
        alt_text=photo.get("alt_description") or "Unsplash photo",
        credit=credit,
    )


async def download_image_for_post(
    download_location: str,
) -> tuple[bytes, str]:
    access_key = required_setting("UNSPLASH_ACCESS_KEY")
    _validate_url(download_location, {"api.unsplash.com"})
    headers = {
        "Authorization": f"Client-ID {access_key}",
        "Accept-Version": "v1",
    }

    async with httpx.AsyncClient(timeout=45) as client:
        download_response = await client.get(
            download_location,
            headers=headers,
        )
        download_response.raise_for_status()
        download_url = download_response.json()["url"]
        _validate_url(download_url, {"images.unsplash.com"})

        image_response = await client.get(download_url)
        image_response.raise_for_status()
        image_data = image_response.content
        image_mime = image_response.headers.get(
            "content-type", ""
        ).split(";", 1)[0]

    if not image_data or len(image_data) > MAX_IMAGE_BYTES:
        raise RuntimeError(
            f"Selected image is empty or exceeds {MAX_IMAGE_BYTES} bytes"
        )
    if image_mime not in {"image/jpeg", "image/png"}:
        raise RuntimeError(f"Unsupported image media type: {image_mime}")
    return image_data, image_mime
