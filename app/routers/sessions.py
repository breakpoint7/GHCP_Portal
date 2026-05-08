"""Session lifecycle router – create, list, destroy container sessions."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from app.routers.auth import UserInfo, get_current_user
from app.schemas.sessions import SessionInfo, SessionList
from app.services.session_manager import SessionManager
from app.telemetry import get_logger

logger = get_logger(__name__)
router = APIRouter(prefix="/sessions", tags=["sessions"])


def _get_session_manager() -> SessionManager:
    """Overridden at startup via app.dependency_overrides."""
    raise NotImplementedError  # pragma: no cover


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@router.post("", response_model=SessionInfo, status_code=201)
async def create_session(
    user: UserInfo = Depends(get_current_user),
    sm: SessionManager = Depends(_get_session_manager),
):
    try:
        return await sm.create_session(user.user_id)
    except Exception as exc:
        logger.exception("Failed to create session")
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("", response_model=SessionList)
async def list_sessions(
    user: UserInfo = Depends(get_current_user),
    sm: SessionManager = Depends(_get_session_manager),
):
    return SessionList(sessions=sm.list_sessions(user.user_id))


@router.get("/{session_id}", response_model=SessionInfo)
async def get_session(
    session_id: str,
    user: UserInfo = Depends(get_current_user),
    sm: SessionManager = Depends(_get_session_manager),
):
    info = await sm.refresh_status(user.user_id, session_id)
    if not info:
        raise HTTPException(status_code=404, detail="Session not found")
    return info


@router.delete("/{session_id}", status_code=204)
async def destroy_session(
    session_id: str,
    user: UserInfo = Depends(get_current_user),
    sm: SessionManager = Depends(_get_session_manager),
):
    info = sm.get_session(user.user_id, session_id)
    if not info:
        raise HTTPException(status_code=404, detail="Session not found")
    await sm.destroy_session(user.user_id, session_id)
