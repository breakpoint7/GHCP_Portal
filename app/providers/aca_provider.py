"""Azure Container Apps Dynamic Sessions provider – used for production at scale."""

from __future__ import annotations

import asyncio

import httpx
from azure.identity import DefaultAzureCredential, ManagedIdentityCredential

from app.config import get_settings
from app.providers.base import (
    CommandResult,
    ContainerProvider,
    ContainerSession,
    SessionConfig,
)
from app.schemas.sessions import SessionStatus
from app.telemetry import get_logger

logger = get_logger(__name__)

# Scope for Azure Container Apps data plane
ACA_SCOPE = "https://dynamicsessions.io/.default"


class ACADynamicSessionsProvider(ContainerProvider):
    """Manages container sessions via ACA Dynamic Sessions REST API."""

    def __init__(self) -> None:
        self._settings = get_settings()
        self._base_url = self._settings.aca_endpoint.rstrip("/")
        self._sessions: dict[str, dict] = {}

        # Use ManagedIdentityCredential in Azure, DefaultAzureCredential locally
        if self._settings.aca_managed_identity_client_id:
            self._credential = ManagedIdentityCredential(
                client_id=self._settings.aca_managed_identity_client_id
            )
        else:
            self._credential = DefaultAzureCredential()

        self._token_cache: str = ""

    async def _get_token(self) -> str:
        """Obtain an Azure AD token for the ACA Dynamic Sessions data plane."""
        try:
            token = await asyncio.to_thread(
                self._credential.get_token, ACA_SCOPE
            )
            return token.token
        except Exception:
            logger.exception("Failed to acquire Azure token")
            raise

    async def _request(
        self, method: str, path: str, session_id: str = "", **kwargs
    ) -> httpx.Response:
        """Send a request proxied through the ACA session pool.

        For custom container sessions, every request is proxied to the
        container's target port.  The `identifier` query param tells ACA
        which session to route to (auto-allocating on first use).
        """
        token = await self._get_token()
        params = kwargs.pop("params", {})
        if session_id:
            params["identifier"] = session_id

        async with httpx.AsyncClient() as client:
            resp = await client.request(
                method,
                f"{self._base_url}{path}",
                headers={"Authorization": f"Bearer {token}"},
                params=params,
                timeout=60,
                **kwargs,
            )
            resp.raise_for_status()
            return resp

    async def create_session(
        self, user_id: str, session_id: str, config: SessionConfig
    ) -> ContainerSession:
        """Create a session by probing the container's health endpoint.

        ACA custom container sessions are auto-allocated on first request.
        We hit /health with the session identifier to trigger allocation.
        """
        # Retry in case the pool is scaling up (429)
        for attempt in range(5):
            try:
                resp = await self._request(
                    "GET", "/health", session_id=session_id
                )
                data = resp.json()
                logger.info(
                    "ACA session %s allocated (attempt %d): %s",
                    session_id, attempt + 1, data,
                )
                break
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 429 and attempt < 4:
                    logger.warning(
                        "Session pool busy (429), retrying in 5s (attempt %d)",
                        attempt + 1,
                    )
                    import asyncio
                    await asyncio.sleep(5)
                else:
                    raise

        # The agent URL is the pool endpoint — all requests go through it
        # with ?identifier= to route to the right container
        self._sessions[session_id] = {
            "container_id": session_id,
            "agent_url": self._base_url,
            "user_id": user_id,
        }

        logger.info("ACA session %s ready, proxied via %s", session_id, self._base_url)

        return ContainerSession(
            session_id=session_id,
            container_id=session_id,
            agent_url=self._base_url,
            status=SessionStatus.RUNNING,
        )

    async def destroy_session(self, session_id: str) -> None:
        try:
            await self._request(
                "POST",
                "/.management/stopSession",
                params={
                    "identifier": session_id,
                    "api-version": "2025-10-02-preview",
                },
            )
            logger.info("ACA session %s stopped", session_id)
        except Exception:
            logger.exception("Error stopping ACA session %s", session_id)
        finally:
            self._sessions.pop(session_id, None)

    async def exec_command(self, session_id: str, command: str) -> CommandResult:
        # Not directly supported via proxy — would need a custom agent endpoint
        return CommandResult(exit_code=-1, stdout="", stderr="exec not supported via ACA proxy")

    async def get_session_status(self, session_id: str) -> SessionStatus:
        try:
            resp = await self._request("GET", "/health", session_id=session_id)
            return SessionStatus.RUNNING
        except Exception:
            return SessionStatus.ERROR

    async def get_session_url(self, session_id: str, port: int) -> str:
        # All requests go through the pool endpoint with ?identifier=
        # Port is not relevant — ACA routes to the container's target port
        return f"{self._base_url}?identifier={session_id}"

    async def build_preview_request(
        self, session_id: str, app_name: str, sub_path: str, query: str
    ) -> tuple[str, dict[str, str]]:
        """Build a fully-authorized URL targeting the container agent's
        /preview/<app>/* proxy endpoint, with the ACA bearer token attached."""
        token = await self._get_token()
        sep = "&" if query else ""
        url = (
            f"{self._base_url}/preview/{app_name}{sub_path}"
            f"?identifier={session_id}{sep}{query}"
        )
        return url, {"Authorization": f"Bearer {token}"}
