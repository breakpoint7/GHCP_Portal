"""Session manager – tracks session state and delegates to the container provider."""

from __future__ import annotations

import uuid
from datetime import datetime

from app.config import get_settings
from app.providers.base import ContainerProvider, ContainerSession, SessionConfig
from app.schemas.sessions import SessionInfo, SessionStatus
from app.services.github_auth import GitHubAuth
from app.telemetry import get_logger

logger = get_logger(__name__)


class SessionManager:
    """Manages the mapping between users and their container sessions."""

    def __init__(self, provider: ContainerProvider, github_auth: GitHubAuth) -> None:
        self._provider = provider
        self._github_auth = github_auth
        # user_id → list[SessionInfo]
        self._sessions: dict[str, dict[str, SessionInfo]] = {}
        self._recover_sessions()

    def _recover_sessions(self) -> None:
        """Rebuild session state from any containers still running in Docker."""
        if hasattr(self._provider, "get_recovered_sessions"):
            for s in self._provider.get_recovered_sessions():
                info = SessionInfo(
                    session_id=s["session_id"],
                    user_id=s["user_id"],
                    status=SessionStatus.RUNNING,
                    container_id=s["container_id"],
                    agent_url=s["agent_url"],
                )
                self._sessions.setdefault(s["user_id"], {})[s["session_id"]] = info
                logger.info(
                    "Recovered session %s for user %s",
                    s["session_id"],
                    s["user_id"],
                )

    async def create_session(self, user_id: str) -> SessionInfo:
        session_id = uuid.uuid4().hex[:12]
        settings = get_settings()

        # Prefer per-user OAuth token; fall back to env var
        github_token = self._github_auth.get_token(user_id) or settings.github_token
        if not github_token:
            raise ValueError(
                "No GitHub token available. Please login with GitHub first."
            )

        config = SessionConfig(
            environment={
                "GITHUB_TOKEN": github_token,
            },
        )

        container: ContainerSession = await self._provider.create_session(
            user_id, session_id, config
        )

        info = SessionInfo(
            session_id=session_id,
            user_id=user_id,
            status=SessionStatus.RUNNING,
            container_id=container.container_id,
            agent_url=container.agent_url,
            created_at=datetime.utcnow(),
        )

        self._sessions.setdefault(user_id, {})[session_id] = info
        logger.info("Created session %s for user %s", session_id, user_id)
        return info

    async def destroy_session(self, user_id: str, session_id: str) -> None:
        await self._provider.destroy_session(session_id)
        user_sessions = self._sessions.get(user_id, {})
        user_sessions.pop(session_id, None)
        logger.info("Destroyed session %s for user %s", session_id, user_id)

    def list_sessions(self, user_id: str) -> list[SessionInfo]:
        return list(self._sessions.get(user_id, {}).values())

    def get_session(self, user_id: str, session_id: str) -> SessionInfo | None:
        return self._sessions.get(user_id, {}).get(session_id)

    async def refresh_status(self, user_id: str, session_id: str) -> SessionInfo | None:
        info = self.get_session(user_id, session_id)
        if not info:
            return None
        status = await self._provider.get_session_status(session_id)
        info.status = status
        return info

    async def get_preview_url(
        self, session_id: str, port: int
    ) -> str:
        return await self._provider.get_session_url(session_id, port)

    def get_github_token(self, user_id: str) -> str | None:
        """Get the user's GitHub token for passing to container agents."""
        return self._github_auth.get_token(user_id)
