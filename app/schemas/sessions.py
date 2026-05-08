"""Pydantic models for session endpoints."""

from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import BaseModel, Field


class SessionStatus(str, Enum):
    STARTING = "starting"
    RUNNING = "running"
    STOPPING = "stopping"
    STOPPED = "stopped"
    ERROR = "error"


class SessionCreate(BaseModel):
    """Request body to create a new session."""
    pass  # No additional fields needed; user_id comes from auth


class SessionInfo(BaseModel):
    session_id: str
    user_id: str
    status: SessionStatus
    container_id: str = ""
    agent_url: str = ""
    created_at: datetime = Field(default_factory=datetime.utcnow)
    apps: list[str] = Field(default_factory=list)


class SessionList(BaseModel):
    sessions: list[SessionInfo]
