"""Authentication router – GitHub OAuth Device Flow + simple header-based identity."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from app.config import Settings, get_settings
from app.services.github_auth import GitHubAuth
from app.telemetry import get_logger

logger = get_logger(__name__)
router = APIRouter(prefix="/auth", tags=["auth"])


class UserInfo(BaseModel):
    user_id: str
    name: str
    email: str


# ---------------------------------------------------------------------------
# Dependency – extract authenticated user from request
# ---------------------------------------------------------------------------

def _get_github_auth() -> GitHubAuth:
    raise NotImplementedError  # pragma: no cover


async def get_current_user(request: Request) -> UserInfo:
    """Extract user identity.

    Checks X-User-Id header first (for POC/dev), then falls back to
    a fixed dev-user identity so the rest of the system works without
    a live auth provider.
    """
    user_id = request.headers.get("X-User-Id")
    if not user_id:
        # Default dev identity so frontend doesn't need to set headers
        user_id = "dev-user"
    return UserInfo(
        user_id=user_id,
        name=request.headers.get("X-User-Name", "Developer"),
        email=request.headers.get("X-User-Email", ""),
    )


# ---------------------------------------------------------------------------
# GitHub OAuth Device Flow routes
# ---------------------------------------------------------------------------

@router.post("/github/device")
async def start_device_flow(
    gh: GitHubAuth = Depends(_get_github_auth),
):
    """Start GitHub OAuth device flow. Returns user_code and verification_uri."""
    try:
        data = await gh.start_device_flow()
        return {
            "user_code": data["user_code"],
            "verification_uri": data["verification_uri"],
            "device_code": data["device_code"],
            "expires_in": data["expires_in"],
            "interval": data.get("interval", 5),
        }
    except ValueError as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    except Exception as exc:
        logger.exception("Device flow error")
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/github/poll")
async def poll_device_flow(
    request: Request,
    gh: GitHubAuth = Depends(_get_github_auth),
):
    """Poll for the access token after user approves the device flow."""
    body = await request.json()
    device_code = body.get("device_code")
    if not device_code:
        raise HTTPException(status_code=400, detail="device_code is required")

    result = await gh.poll_for_token(device_code)

    if "error" in result:
        # authorization_pending, slow_down, expired_token, etc.
        return result

    token = result.get("access_token")
    if not token:
        raise HTTPException(status_code=500, detail="No token in response")

    # Fetch GitHub user info
    user_info = await gh.fetch_github_user(token)
    user_id = str(user_info.get("id", "unknown"))

    gh.store_token(user_id, token, user_info)

    return {
        "authenticated": True,
        "user_id": user_id,
        "login": user_info.get("login"),
        "name": user_info.get("name", user_info.get("login")),
        "avatar_url": user_info.get("avatar_url"),
    }


@router.get("/github/status")
async def github_auth_status(
    user: UserInfo = Depends(get_current_user),
    gh: GitHubAuth = Depends(_get_github_auth),
):
    """Check if the current user has a GitHub token stored."""
    gh_user = gh.get_user(user.user_id)
    return {
        "authenticated": gh.is_authenticated(user.user_id),
        "login": gh_user.get("login") if gh_user else None,
        "name": gh_user.get("name") if gh_user else None,
        "avatar_url": gh_user.get("avatar_url") if gh_user else None,
    }


@router.post("/github/logout")
async def github_logout(
    user: UserInfo = Depends(get_current_user),
    gh: GitHubAuth = Depends(_get_github_auth),
):
    gh.logout(user.user_id)
    return {"message": "Logged out of GitHub"}


# ---------------------------------------------------------------------------
# Legacy routes
# ---------------------------------------------------------------------------

@router.get("/me", response_model=UserInfo)
async def me(user: UserInfo = Depends(get_current_user)):
    return user
