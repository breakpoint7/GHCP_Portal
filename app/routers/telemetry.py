"""Telemetry router – exposes debug/telemetry data from container sessions."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from app.routers.auth import UserInfo, get_current_user
from app.services.container_orchestrator import ContainerOrchestrator
from app.telemetry import get_logger

logger = get_logger(__name__)
router = APIRouter(prefix="/telemetry", tags=["telemetry"])


def _get_orchestrator() -> ContainerOrchestrator:
    raise NotImplementedError  # pragma: no cover


@router.get("/sessions/{session_id}")
async def get_session_telemetry(
    session_id: str,
    user: UserInfo = Depends(get_current_user),
    orch: ContainerOrchestrator = Depends(_get_orchestrator),
):
    try:
        return await orch.get_telemetry(user.user_id, session_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/sessions/{session_id}/audit")
async def get_session_audit(
    session_id: str,
    user: UserInfo = Depends(get_current_user),
    orch: ContainerOrchestrator = Depends(_get_orchestrator),
):
    try:
        return await orch.get_audit_log(user.user_id, session_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/sessions/{session_id}/metrics")
async def get_session_metrics(
    session_id: str,
    user: UserInfo = Depends(get_current_user),
    orch: ContainerOrchestrator = Depends(_get_orchestrator),
):
    try:
        return await orch.get_metrics(user.user_id, session_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
