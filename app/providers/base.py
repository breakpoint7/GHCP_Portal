"""Container provider protocol – the abstraction that makes Docker and ACA interchangeable."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from app.schemas.sessions import SessionStatus


@dataclass
class SessionConfig:
    """Configuration passed when creating a container session."""
    image: str = ""
    environment: dict[str, str] = field(default_factory=dict)
    labels: dict[str, str] = field(default_factory=dict)


@dataclass
class ContainerSession:
    """Represents a running (or recently-stopped) container session."""
    session_id: str
    container_id: str
    agent_url: str  # Base URL to reach the session agent API
    status: SessionStatus = SessionStatus.STARTING


@dataclass
class CommandResult:
    exit_code: int
    stdout: str
    stderr: str


@runtime_checkable
class ContainerProvider(Protocol):
    """Protocol that every container backend must implement."""

    async def create_session(
        self, user_id: str, session_id: str, config: SessionConfig
    ) -> ContainerSession: ...

    async def destroy_session(self, session_id: str) -> None: ...

    async def exec_command(
        self, session_id: str, command: str
    ) -> CommandResult: ...

    async def get_session_status(self, session_id: str) -> SessionStatus: ...

    async def get_session_url(self, session_id: str, port: int) -> str: ...

    async def build_preview_request(
        self, session_id: str, app_name: str, sub_path: str, query: str
    ) -> tuple[str, dict[str, str]]:
        """Return (target_url, extra_headers) for proxying a preview request.

        Default implementation falls back to the session URL — providers that
        require auth headers (ACA) override this.
        """
        ...
