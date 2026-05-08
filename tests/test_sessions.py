"""Tests for session lifecycle endpoints."""

from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app
from app.providers.base import (
    CommandResult,
    ContainerProvider,
    ContainerSession,
    SessionConfig,
)
from app.schemas.sessions import SessionStatus
from app.services.session_manager import SessionManager
from app.routers import sessions as sessions_router


# ── Fake provider ────────────────────────────────────────────────────────────

class FakeProvider(ContainerProvider):
    def __init__(self):
        self._sessions: dict[str, ContainerSession] = {}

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


# ── Fixtures ─────────────────────────────────────────────────────────────────

@pytest.fixture
def fake_sm():
    return SessionManager(FakeProvider())


@pytest.fixture
def client(fake_sm):
    app.dependency_overrides[sessions_router._get_session_manager] = lambda: fake_sm
    yield AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    app.dependency_overrides.clear()


# ── Tests ────────────────────────────────────────────────────────────────────

HEADERS = {"X-User-Id": "test-user", "X-User-Name": "Tester"}


@pytest.mark.anyio
async def test_create_session(client):
    resp = await client.post("/sessions", headers=HEADERS)
    assert resp.status_code == 201
    data = resp.json()
    assert data["user_id"] == "test-user"
    assert data["status"] == "running"


@pytest.mark.anyio
async def test_list_sessions(client):
    await client.post("/sessions", headers=HEADERS)
    resp = await client.get("/sessions", headers=HEADERS)
    assert resp.status_code == 200
    assert len(resp.json()["sessions"]) == 1


@pytest.mark.anyio
async def test_destroy_session(client):
    create_resp = await client.post("/sessions", headers=HEADERS)
    sid = create_resp.json()["session_id"]
    resp = await client.delete(f"/sessions/{sid}", headers=HEADERS)
    assert resp.status_code == 204

    list_resp = await client.get("/sessions", headers=HEADERS)
    assert len(list_resp.json()["sessions"]) == 0


@pytest.mark.anyio
async def test_session_not_found(client):
    resp = await client.get("/sessions/nonexistent", headers=HEADERS)
    assert resp.status_code == 404
