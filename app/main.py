import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field
from starlette.middleware.sessions import SessionMiddleware

from app.config import APP_SECRET_KEY
from app.linkedin_client import create_post
from app.storage import initialize_database, save_linkedin_account

app = FastAPI(title="DailyPublisher")

app.add_middleware(
    SessionMiddleware,
    secret_key=APP_SECRET_KEY,
    same_site="lax",
    https_only=False,
)

SCOPES = "openid profile w_member_social"


class LinkedInPostRequest(BaseModel):
    text: str = Field(min_length=1, max_length=3000)


initialize_database()


@app.get("/")
async def home():
    return {
        "app": "DailyPublisher",
        "status": "running",
        "approval_required": True,
    }


@app.get("/auth/linkedin")
async def linkedin_login(request: Request):
    from app.config import required_setting

    state = secrets.token_urlsafe(32)
    request.session["linkedin_state"] = state
    params = {
        "response_type": "code",
        "client_id": required_setting("LINKEDIN_CLIENT_ID"),
        "redirect_uri": required_setting("LINKEDIN_REDIRECT_URI"),
        "state": state,
        "scope": SCOPES,
    }
    authorization_url = (
        "https://www.linkedin.com/oauth/v2/authorization?"
        + urlencode(params)
    )
    return RedirectResponse(authorization_url)


@app.get("/auth/linkedin/callback")
async def linkedin_callback(request: Request):
    from app.config import required_setting

    error = request.query_params.get("error")
    if error:
        raise HTTPException(
            status_code=400,
            detail=f"LinkedIn authorization failed: {error}",
        )

    code = request.query_params.get("code")
    returned_state = request.query_params.get("state")
    expected_state = request.session.get("linkedin_state")

    if not code:
        raise HTTPException(
            status_code=400,
            detail=(
                "LinkedIn did not return an authorization code. "
                "Approve access and try again."
            ),
        )
    if not expected_state:
        raise HTTPException(
            status_code=400,
            detail=(
                "OAuth session state is missing. Start the flow from "
                "http://localhost:8000/auth/linkedin and use the same host "
                "for the callback."
            ),
        )
    if not secrets.compare_digest(returned_state or "", expected_state):
        raise HTTPException(status_code=400, detail="Invalid OAuth state")

    request.session.pop("linkedin_state", None)
    token_data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": required_setting("LINKEDIN_REDIRECT_URI"),
        "client_id": required_setting("LINKEDIN_CLIENT_ID"),
        "client_secret": required_setting("LINKEDIN_CLIENT_SECRET"),
    }

    async with httpx.AsyncClient(timeout=30) as client:
        token_response = await client.post(
            "https://www.linkedin.com/oauth/v2/accessToken",
            data=token_data,
        )
        if token_response.is_error:
            raise HTTPException(
                status_code=token_response.status_code,
                detail=token_response.text,
            )
        token_json = token_response.json()

        profile_response = await client.get(
            "https://api.linkedin.com/v2/userinfo",
            headers={
                "Authorization": f"Bearer {token_json['access_token']}"
            },
        )
        if profile_response.is_error:
            raise HTTPException(
                status_code=profile_response.status_code,
                detail=profile_response.text,
            )
        profile = profile_response.json()

    now = datetime.now(timezone.utc)
    access_expires_at = now + timedelta(
        seconds=int(token_json["expires_in"])
    )
    refresh_expires_at = None
    if token_json.get("refresh_token_expires_in"):
        refresh_expires_at = now + timedelta(
            seconds=int(token_json["refresh_token_expires_in"])
        )

    member_urn = f"urn:li:person:{profile['sub']}"
    save_linkedin_account(
        member_urn=member_urn,
        display_name=profile.get("name"),
        access_token=token_json["access_token"],
        refresh_token=token_json.get("refresh_token"),
        access_expires_at=access_expires_at,
        refresh_expires_at=refresh_expires_at,
    )
    request.session.clear()

    return JSONResponse(
        {
            "message": "LinkedIn connected successfully!",
            "name": profile.get("name"),
            "member_urn": member_urn,
            "expires_in": token_json.get("expires_in"),
            "stored": "encrypted in the local database",
        }
    )


@app.post("/linkedin/post")
async def create_linkedin_post(post: LinkedInPostRequest):
    post_id = await create_post(post.text)
    return JSONResponse(
        status_code=201,
        content={
            "message": "LinkedIn post published successfully",
            "post_id": post_id,
        }
    )
