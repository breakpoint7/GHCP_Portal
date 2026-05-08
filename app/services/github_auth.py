"""GitHub OAuth Device Flow service.

Implements the GitHub device flow so users can authenticate by visiting
a URL and entering a short code — no PATs or client secrets required.
"""

from __future__ import annotations

import httpx

from app.config import get_settings
from app.telemetry import get_logger

logger = get_logger(__name__)

GITHUB_DEVICE_CODE_URL = "https://github.com/login/device/code"
GITHUB_ACCESS_TOKEN_URL = "https://github.com/login/oauth/access_token"
GITHUB_USER_URL = "https://api.github.com/user"


class GitHubAuth:
    """Manages GitHub OAuth device flow and token storage per user."""

    def __init__(self) -> None:
        # user_id → github access token
        self._tokens: dict[str, str] = {}
        # user_id → github user info
        self._users: dict[str, dict] = {}

    async def start_device_flow(self) -> dict:
        """Start a GitHub device flow and return the user/verification codes."""
        settings = get_settings()
        if not settings.github_oauth_client_id:
            raise ValueError(
                "GITHUB_OAUTH_CLIENT_ID not configured. "
                "Create a GitHub OAuth App and set the client ID."
            )

        async with httpx.AsyncClient() as client:
            resp = await client.post(
                GITHUB_DEVICE_CODE_URL,
                data={
                    "client_id": settings.github_oauth_client_id,
                    "scope": "copilot",
                },
                headers={"Accept": "application/json"},
            )
            resp.raise_for_status()
            data = resp.json()

        logger.info(
            "Device flow started – user_code=%s, expires_in=%s",
            data.get("user_code"),
            data.get("expires_in"),
        )
        return data

    async def poll_for_token(self, device_code: str) -> dict:
        """Poll GitHub for the access token after user authorizes.

        Returns {"access_token": "...", "token_type": "...", ...} on success,
        or {"error": "authorization_pending"} if the user hasn't approved yet.
        """
        settings = get_settings()

        async with httpx.AsyncClient() as client:
            resp = await client.post(
                GITHUB_ACCESS_TOKEN_URL,
                data={
                    "client_id": settings.github_oauth_client_id,
                    "device_code": device_code,
                    "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                },
                headers={"Accept": "application/json"},
            )
            resp.raise_for_status()
            return resp.json()

    async def fetch_github_user(self, token: str) -> dict:
        """Fetch the authenticated GitHub user's profile."""
        async with httpx.AsyncClient() as client:
            resp = await client.get(
                GITHUB_USER_URL,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/json",
                },
            )
            resp.raise_for_status()
            return resp.json()

    def store_token(self, user_id: str, token: str, user_info: dict) -> None:
        self._tokens[user_id] = token
        self._users[user_id] = user_info
        logger.info("Stored GitHub token for user %s (%s)", user_id, user_info.get("login"))

    def get_token(self, user_id: str) -> str | None:
        return self._tokens.get(user_id)

    def get_user(self, user_id: str) -> dict | None:
        return self._users.get(user_id)

    def is_authenticated(self, user_id: str) -> bool:
        return user_id in self._tokens

    def logout(self, user_id: str) -> None:
        self._tokens.pop(user_id, None)
        self._users.pop(user_id, None)
