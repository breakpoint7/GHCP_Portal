"""Docker Desktop container provider – used for local development."""

from __future__ import annotations

import asyncio
from typing import Any

import docker
from docker.errors import NotFound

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


class DockerProvider(ContainerProvider):
    """Manages container sessions via the local Docker daemon."""

    def __init__(self) -> None:
        self._client: docker.DockerClient = docker.from_env()
        self._settings = get_settings()
        # Track session_id → container_id mapping
        self._sessions: dict[str, str] = {}
        self._ensure_network()
        self._recover_existing_sessions()

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _ensure_network(self) -> None:
        try:
            self._client.networks.get(self._settings.docker_network)
        except NotFound:
            self._client.networks.create(
                self._settings.docker_network, driver="bridge"
            )
            logger.info("Created Docker network %s", self._settings.docker_network)

    def _recover_existing_sessions(self) -> None:
        """Find containers from previous runs and rebuild the session map."""
        try:
            containers = self._client.containers.list(
                filters={"label": "ghcp.session_id"},
                all=True,
            )
            for c in containers:
                session_id = c.labels.get("ghcp.session_id", "")
                if session_id and c.status == "running":
                    self._sessions[session_id] = c.id
                    logger.info(
                        "Recovered running session %s (container %s)",
                        session_id,
                        c.short_id,
                    )
                elif c.status != "running":
                    # Clean up stopped/dead containers from previous runs
                    try:
                        c.remove(force=True)
                        logger.info("Cleaned up stopped container %s", c.short_id)
                    except Exception:
                        pass
        except Exception:
            logger.exception("Error recovering existing sessions")

    def get_recovered_sessions(self) -> list[dict]:
        """Return info about recovered sessions for the SessionManager."""
        result = []
        for session_id, cid in self._sessions.items():
            try:
                c = self._client.containers.get(cid)
                user_id = c.labels.get("ghcp.user_id", "unknown")
                agent_port = self._resolve_host_port(c, self._settings.docker_agent_port)
                result.append({
                    "session_id": session_id,
                    "user_id": user_id,
                    "container_id": cid,
                    "agent_url": f"http://localhost:{agent_port}",
                })
            except Exception:
                pass
        return result

    def _container(self, session_id: str) -> Any:
        cid = self._sessions.get(session_id)
        if not cid:
            raise ValueError(f"Unknown session: {session_id}")
        return self._client.containers.get(cid)

    # ------------------------------------------------------------------
    # ContainerProvider implementation
    # ------------------------------------------------------------------

    async def create_session(
        self, user_id: str, session_id: str, config: SessionConfig
    ) -> ContainerSession:
        image = config.image or self._settings.docker_image
        env = {
            "SESSION_ID": session_id,
            "USER_ID": user_id,
            **config.environment,
        }
        labels = {
            "ghcp.session_id": session_id,
            "ghcp.user_id": user_id,
            **config.labels,
        }

        container = await asyncio.to_thread(
            self._client.containers.run,
            image,
            detach=True,
            name=f"ghcp-session-{session_id}",
            environment=env,
            labels=labels,
            network=self._settings.docker_network,
            ports={
                f"{self._settings.docker_agent_port}/tcp": None,  # random host port
                # Map worker app preview ports so they're accessible from the browser
                "3001/tcp": None,
                "3002/tcp": None,
                "3003/tcp": None,
                "3004/tcp": None,
                "3005/tcp": None,
            },
            remove=False,
        )

        self._sessions[session_id] = container.id

        # Wait for port mappings to become available
        agent_port = await self._wait_for_port(container, self._settings.docker_agent_port)
        agent_url = f"http://localhost:{agent_port}"

        logger.info(
            "Session %s started – container %s, agent at %s",
            session_id,
            container.short_id,
            agent_url,
        )

        return ContainerSession(
            session_id=session_id,
            container_id=container.id,
            agent_url=agent_url,
            status=SessionStatus.RUNNING,
        )

    async def destroy_session(self, session_id: str) -> None:
        try:
            container = self._container(session_id)
            await asyncio.to_thread(container.stop, timeout=10)
            await asyncio.to_thread(container.remove, force=True)
            logger.info("Session %s destroyed", session_id)
        except Exception:
            logger.exception("Error destroying session %s", session_id)
        finally:
            self._sessions.pop(session_id, None)

    async def exec_command(self, session_id: str, command: str) -> CommandResult:
        container = self._container(session_id)
        exit_code, output = await asyncio.to_thread(
            container.exec_run, command, demux=True
        )
        stdout = (output[0] or b"").decode() if isinstance(output, tuple) else (output or b"").decode()
        stderr = (output[1] or b"").decode() if isinstance(output, tuple) else ""
        return CommandResult(exit_code=exit_code, stdout=stdout, stderr=stderr)

    async def get_session_status(self, session_id: str) -> SessionStatus:
        try:
            container = self._container(session_id)
            await asyncio.to_thread(container.reload)
            status_map = {
                "running": SessionStatus.RUNNING,
                "exited": SessionStatus.STOPPED,
                "created": SessionStatus.STARTING,
            }
            return status_map.get(container.status, SessionStatus.ERROR)
        except Exception:
            return SessionStatus.ERROR

    async def get_session_url(self, session_id: str, port: int) -> str:
        container = self._container(session_id)
        await asyncio.to_thread(container.reload)
        host_port = self._resolve_host_port(container, port)
        return f"http://localhost:{host_port}"

    async def build_preview_request(
        self, session_id: str, app_name: str, sub_path: str, query: str
    ) -> tuple[str, dict[str, str]]:
        """Forward to the container agent's preview proxy on the host port."""
        container = self._container(session_id)
        await asyncio.to_thread(container.reload)
        # Agent listens on container port 8080 (the AGENT_PORT)
        host_port = self._resolve_host_port(container, 8080)
        path = sub_path if sub_path.startswith("/") else f"/{sub_path}"
        url = f"http://localhost:{host_port}/preview/{app_name}{path}"
        if query:
            url = f"{url}?{query}"
        return url, {}

    # ------------------------------------------------------------------

    @staticmethod
    def _resolve_host_port(container: Any, container_port: int) -> int:
        ports = container.attrs.get("NetworkSettings", {}).get("Ports", {})
        key = f"{container_port}/tcp"
        bindings = ports.get(key)
        if bindings:
            return int(bindings[0]["HostPort"])
        raise RuntimeError(
            f"Port {container_port} not mapped for container {container.short_id}"
        )

    async def _wait_for_port(
        self, container: Any, container_port: int, retries: int = 10, delay: float = 0.5
    ) -> int:
        """Reload container state until the port mapping is available."""
        for i in range(retries):
            await asyncio.to_thread(container.reload)
            try:
                return self._resolve_host_port(container, container_port)
            except RuntimeError:
                if i == retries - 1:
                    raise
                await asyncio.sleep(delay)
