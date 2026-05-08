"""Pydantic models for worker app endpoints."""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel


class AppStatus(str, Enum):
    CREATED = "created"
    BUILDING = "building"
    RUNNING = "running"
    STOPPED = "stopped"
    ERROR = "error"


class AppInfo(BaseModel):
    name: str
    status: AppStatus
    preview_url: str | None = None
    port: int | None = None


class AppList(BaseModel):
    session_id: str
    apps: list[AppInfo]


class AppExport(BaseModel):
    name: str
    download_url: str
