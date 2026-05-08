"""Tests for the container provider abstraction."""

from __future__ import annotations

import pytest

from app.providers.base import (
    ContainerProvider,
    ContainerSession,
    CommandResult,
    SessionConfig,
)
from app.schemas.sessions import SessionStatus


class InMemoryProvider(ContainerProvider):
    """Minimal in-memory provider for unit tests."""

    def __init__(self):
        self._store: dict[str, ContainerSession] = {}

    async def create_session(self, user_id, session_id, config):
        cs = ContainerSession(
            session_id=session_id,
            container_id=f"mem-{session_id}",
            agent_url=f"http://mem:{session_id}",
            status=SessionStatus.RUNNING,
        )
        self._store[session_id] = cs
        return cs

    async def destroy_session(self, session_id):
        self._store.pop(session_id, None)

    async def exec_command(self, session_id, command):
        return CommandResult(exit_code=0, stdout=command, stderr="")

    async def get_session_status(self, session_id):
        cs = self._store.get(session_id)
        return cs.status if cs else SessionStatus.STOPPED

    async def get_session_url(self, session_id, port):
        return f"http://mem:{port}"


@pytest.mark.anyio
async def test_create_and_destroy():
    p = InMemoryProvider()
    cs = await p.create_session("u1", "s1", SessionConfig())
    assert cs.session_id == "s1"
    assert cs.status == SessionStatus.RUNNING

    await p.destroy_session("s1")
    status = await p.get_session_status("s1")
    assert status == SessionStatus.STOPPED


@pytest.mark.anyio
async def test_exec_command():
    p = InMemoryProvider()
    await p.create_session("u1", "s1", SessionConfig())
    result = await p.exec_command("s1", "echo hello")
    assert result.exit_code == 0
    assert result.stdout == "echo hello"


@pytest.mark.anyio
async def test_provider_is_protocol_compliant():
    assert isinstance(InMemoryProvider(), ContainerProvider)
