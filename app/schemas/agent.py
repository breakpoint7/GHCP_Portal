"""Pydantic models for agent / prompt endpoints."""

from __future__ import annotations

from pydantic import BaseModel


class PromptRequest(BaseModel):
    prompt: str
    app_name: str | None = None  # Target a specific app, or None for new app


class PromptResponse(BaseModel):
    session_id: str
    message: str
    app_name: str | None = None
    preview_url: str | None = None


class StreamEvent(BaseModel):
    event: str  # "status", "log", "error", "done"
    data: str
    app_name: str | None = None
