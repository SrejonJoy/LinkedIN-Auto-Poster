from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from fastapi import HTTPException

from app.config import LINKEDIN_VERSION, required_setting
from app.storage import get_linkedin_account, save_linkedin_account

LINKEDIN_API = "https://api.linkedin.com"


def _headers(access_token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
        "LinkedIn-Version": LINKEDIN_VERSION,
        "X-Restli-Protocol-Version": "2.0.0",
    }


async def _valid_account() -> dict[str, Any]:
    account = get_linkedin_account()
    if account is None:
        raise HTTPException(
            status_code=401,
            detail="Connect a LinkedIn account before posting",
        )

    now = datetime.now(timezone.utc)
    expiry = account["access_expires_at"].astimezone(timezone.utc)
    if expiry > now + timedelta(minutes=5):
        return account

    refresh_expiry = account["refresh_expires_at"]
    if not account["refresh_token"] or (
        refresh_expiry and refresh_expiry.astimezone(timezone.utc) <= now
    ):
        raise HTTPException(
            status_code=401,
            detail="LinkedIn access expired; reconnect at /auth/linkedin",
        )

    token_data = {
        "grant_type": "refresh_token",
        "refresh_token": account["refresh_token"],
        "client_id": required_setting("LINKEDIN_CLIENT_ID"),
        "client_secret": required_setting("LINKEDIN_CLIENT_SECRET"),
    }
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.post(
            f"{LINKEDIN_API}/oauth/v2/accessToken",
            data=token_data,
        )
    if response.is_error:
        raise HTTPException(
            status_code=response.status_code,
            detail=f"LinkedIn token refresh failed: {response.text}",
        )

    token_json = response.json()
    access_expires_at = now + timedelta(
        seconds=int(token_json.get("expires_in", 0))
    )
    refreshed_token = token_json.get("refresh_token") or account["refresh_token"]
    refresh_expires_at = account["refresh_expires_at"]
    if token_json.get("refresh_token_expires_in"):
        refresh_expires_at = now + timedelta(
            seconds=int(token_json["refresh_token_expires_in"])
        )
    save_linkedin_account(
        member_urn=account["member_urn"],
        display_name=account["display_name"],
        access_token=token_json["access_token"],
        refresh_token=refreshed_token,
        access_expires_at=access_expires_at,
        refresh_expires_at=refresh_expires_at,
    )
    account["access_token"] = token_json["access_token"]
    account["access_expires_at"] = access_expires_at
    account["refresh_token"] = refreshed_token
    account["refresh_expires_at"] = refresh_expires_at
    return account


async def create_post(
    text: str,
    image_data: bytes | None = None,
    image_mime: str | None = None,
) -> str | None:
    account = await _valid_account()
    headers = _headers(account["access_token"])
    image_urn = None

    async with httpx.AsyncClient(timeout=60) as client:
        if image_data is not None:
            if image_mime not in {"image/jpeg", "image/png"}:
                raise HTTPException(
                    status_code=400,
                    detail="LinkedIn posts support only validated JPEG or PNG images",
                )
            initialize_response = await client.post(
                f"{LINKEDIN_API}/rest/images?action=initializeUpload",
                headers=headers,
                json={
                    "initializeUploadRequest": {
                        "owner": account["member_urn"]
                    }
                },
            )
            if initialize_response.is_error:
                raise HTTPException(
                    status_code=initialize_response.status_code,
                    detail=initialize_response.text,
                )
            upload_info = initialize_response.json()["value"]
            image_urn = upload_info["image"]
            upload_response = await client.put(
                upload_info["uploadUrl"],
                headers={
                    "Authorization": f"Bearer {account['access_token']}",
                    "Content-Type": image_mime,
                },
                content=image_data,
            )
            if upload_response.is_error:
                raise HTTPException(
                    status_code=upload_response.status_code,
                    detail=upload_response.text,
                )

        payload = {
            "author": account["member_urn"],
            "commentary": text,
            "visibility": "PUBLIC",
            "distribution": {
                "feedDistribution": "MAIN_FEED",
                "targetEntities": [],
                "thirdPartyDistributionChannels": [],
            },
            "lifecycleState": "PUBLISHED",
            "isReshareDisabledByAuthor": False,
        }
        if image_urn:
            payload["content"] = {"media": {"title": "Post image", "id": image_urn}}

        response = await client.post(
            f"{LINKEDIN_API}/rest/posts",
            headers=headers,
            json=payload,
        )
        if response.is_error:
            raise HTTPException(
                status_code=response.status_code,
                detail=response.text,
            )
        return response.headers.get("x-restli-id")
