"""Tests for the agent / prompt relay."""

from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app
from app.providers.base import (
    ContainerProvider,
    ContainerSession,
    CommandResult,
    SessionConfig,
)
from app.schemas.sessions import SessionStatus
from app.services.session_manager import SessionManager
from app.services.container_orchestrator import ContainerOrchestrator
from app.routers import sessions as sessions_router
from app.routers import agent as agent_router


class FakeProvider(ContainerProvider):
    def __init__(self):
        self._sessions = {}

    async def create_session(self, user_id, session_id, config):
        cs = ContainerSession(
            session_id=session_id,
            container_id=f"fake-{session_id}",
            agent_url="http://fake:8080",
            status=SessionStatus.RUNNING,
        )
        self._sessions[session_id] = cs
        return cs

    async def destroy_session(self, session_id):
        self._sessions.pop(session_id, None)

    async def exec_command(self, session_id, command):
        return CommandResult(exit_code=0, stdout="ok", stderr="")

    async def get_session_status(self, session_id):
        cs = self._sessions.get(session_id)
        return cs.status if cs else SessionStatus.STOPPED

    async def get_session_url(self, session_id, port):
        return f"http://fake:{port}"


HEADERS = {"X-User-Id": "test-user", "X-User-Name": "Tester"}


@pytest.fixture
def services():
    provider = FakeProvider()
    sm = SessionManager(provider)
    orch = ContainerOrchestrator(sm)
    return sm, orch


@pytest.fixture
def client(services):
    sm, orch = services
    app.dependency_overrides[sessions_router._get_session_manager] = lambda: sm
    app.dependency_overrides[agent_router._get_session_manager] = lambda: sm
    app.dependency_overrides[agent_router._get_orchestrator] = lambda: orch
    yield AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    app.dependency_overrides.clear()


@pytest.mark.anyio
async def test_prompt_without_session_returns_404(client):
    resp = await client.post(
        "/sessions/fake-id/prompt",
        json={"prompt": "build me a todo app"},
        headers=HEADERS,
    )
    assert resp.status_code == 404
