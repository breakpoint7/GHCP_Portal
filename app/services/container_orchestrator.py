"""Container orchestrator – high-level operations on top of session manager."""

from __future__ import annotations

import time

import httpx

from app.services.session_manager import SessionManager
from app.schemas.agent import PromptRequest, PromptResponse
from app.schemas.apps import AppInfo, AppList, AppStatus
from app.telemetry import get_logger

logger = get_logger(__name__)

AGENT_TIMEOUT = 120  # seconds – Copilot SDK calls can be slow

# Refresh the cached Azure token a bit before it expires.
_ACA_TOKEN_REFRESH_MARGIN_SEC = 300


class ContainerOrchestrator:
    """Sends commands to the session agent running inside a container."""

    def __init__(self, session_manager: SessionManager) -> None:
        self._sm = session_manager
        # Lazy ACA bits — only created if/when the ACA provider is in use.
        self._aca_credential = None
        self._aca_token: str | None = None
        self._aca_token_expires_on: float = 0.0

    def _agent_url(self, user_id: str, session_id: str) -> str:
        info = self._sm.get_session(user_id, session_id)
        if not info:
            raise ValueError(f"Session {session_id} not found for user {user_id}")
        return info.agent_url

    def _build_params(self, session_id: str) -> dict:
        """Return query params needed for ACA proxy (identifier), or empty for Docker."""
        from app.config import get_settings, ContainerProviderType
        settings = get_settings()
        if settings.container_provider == ContainerProviderType.ACA:
            return {"identifier": session_id}
        return {}

    def _build_headers(self, session_id: str) -> dict:
        """Return auth headers for ACA requests, or empty for Docker.

        The token is cached and reused until shortly before its expiry so we
        don't shell out to `az` (or hit IMDS) on every request — important
        because the telemetry pane polls /telemetry once per ~1.5 s.
        """
        from app.config import get_settings, ContainerProviderType
        settings = get_settings()
        if settings.container_provider != ContainerProviderType.ACA:
            return {}

        now = time.time()
        if (
            not self._aca_token
            or now >= self._aca_token_expires_on - _ACA_TOKEN_REFRESH_MARGIN_SEC
        ):
            from azure.identity import DefaultAzureCredential
            if self._aca_credential is None:
                self._aca_credential = DefaultAzureCredential()
            token = self._aca_credential.get_token(
                "https://dynamicsessions.io/.default"
            )
            self._aca_token = token.token
            self._aca_token_expires_on = float(token.expires_on)

        return {"Authorization": f"Bearer {self._aca_token}"}

    async def _call(
        self, method: str, user_id: str, session_id: str, path: str, **kwargs
    ) -> httpx.Response:
        """Make an HTTP call to the session agent, handling ACA proxy params."""
        base = self._agent_url(user_id, session_id)
        params = {**self._build_params(session_id), **kwargs.pop("params", {})}
        headers = {**self._build_headers(session_id), **kwargs.pop("headers", {})}
        async with httpx.AsyncClient(timeout=kwargs.pop("timeout", 30)) as client:
            resp = await client.request(
                method,
                f"{base}{path}",
                params=params,
                headers=headers,
                **kwargs,
            )
            resp.raise_for_status()
            return resp

    # ------------------------------------------------------------------
    # Agent / prompt relay
    # ------------------------------------------------------------------

    async def send_prompt(
        self, user_id: str, session_id: str, req: PromptRequest
    ) -> PromptResponse:
        # Include the user's GitHub token so the container agent can
        # authenticate to the Copilot SDK on behalf of this user
        github_token = self._sm.get_github_token(user_id)
        body = req.model_dump()
        if github_token:
            body["github_token"] = github_token

        resp = await self._call(
            "POST", user_id, session_id, "/agent/prompt",
            json=body, timeout=AGENT_TIMEOUT,
        )
        data = resp.json()

        # Build a Studio-relative preview URL. The /sessions/{id}/preview/
        # {app}/ endpoint proxies to the container's worker app, attaching
        # provider-specific auth (ACA bearer token + identifier query).
        preview_url = None
        app_name = data.get("app_name")
        if app_name and data.get("preview_url"):
            preview_url = f"/sessions/{session_id}/preview/{app_name}/"

        return PromptResponse(
            session_id=session_id,
            message=data.get("message", ""),
            app_name=app_name,
            preview_url=preview_url,
        )

    # ------------------------------------------------------------------
    # Worker app management
    # ------------------------------------------------------------------

    async def list_apps(self, user_id: str, session_id: str) -> AppList:
        resp = await self._call("GET", user_id, session_id, "/apps")
        data = resp.json()

        apps = [
            AppInfo(
                name=a["name"],
                status=AppStatus(a.get("status", "created")),
                preview_url=(
                    f"/sessions/{session_id}/preview/{a['name']}/"
                    if a.get("preview_url")
                    else None
                ),
                port=a.get("port"),
            )
            for a in data.get("apps", [])
        ]
        return AppList(session_id=session_id, apps=apps)

    async def start_preview(
        self, user_id: str, session_id: str, app_name: str
    ) -> AppInfo:
        resp = await self._call(
            "POST", user_id, session_id, f"/apps/{app_name}/start", timeout=60,
        )
        data = resp.json()

        # Always proxy through the Studio so ACA's bearer-auth requirement
        # is satisfied transparently. Docker is proxied too for consistency.
        port = data.get("port", 3001)
        preview_url = f"/sessions/{session_id}/preview/{app_name}/"

        return AppInfo(
            name=app_name,
            status=AppStatus.RUNNING,
            preview_url=preview_url,
            port=port,
        )

    async def stop_preview(
        self, user_id: str, session_id: str, app_name: str
    ) -> None:
        await self._call("POST", user_id, session_id, f"/apps/{app_name}/stop")

    async def export_app(
        self, user_id: str, session_id: str, app_name: str
    ) -> bytes:
        resp = await self._call(
            "POST", user_id, session_id, f"/apps/{app_name}/export", timeout=120,
        )
        return resp.content

    async def delete_app(
        self, user_id: str, session_id: str, app_name: str
    ) -> None:
        await self._call("DELETE", user_id, session_id, f"/apps/{app_name}")

    # ------------------------------------------------------------------
    # File browsing
    # ------------------------------------------------------------------

    async def list_files(
        self, user_id: str, session_id: str, app_name: str
    ) -> list[dict]:
        resp = await self._call("GET", user_id, session_id, f"/apps/{app_name}/files")
        return resp.json().get("files", [])

    async def read_file(
        self, user_id: str, session_id: str, app_name: str, file_path: str
    ) -> dict:
        resp = await self._call("GET", user_id, session_id, f"/apps/{app_name}/files/{file_path}")
        return resp.json()

    # ------------------------------------------------------------------
    # Telemetry
    # ------------------------------------------------------------------

    async def get_telemetry(self, user_id: str, session_id: str) -> dict:
        resp = await self._call("GET", user_id, session_id, "/telemetry", timeout=15)
        return resp.json()

    async def get_audit_log(self, user_id: str, session_id: str) -> dict:
        resp = await self._call("GET", user_id, session_id, "/telemetry/audit", timeout=15)
        return resp.json()

    async def get_metrics(self, user_id: str, session_id: str) -> dict:
        resp = await self._call("GET", user_id, session_id, "/telemetry/metrics", timeout=15)
        return resp.json()
