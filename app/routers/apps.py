"""Worker app management router – list, preview, export, delete apps."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response

from app.routers.auth import UserInfo, get_current_user
from app.schemas.apps import AppInfo, AppList
from app.services.container_orchestrator import ContainerOrchestrator
from app.telemetry import get_logger

logger = get_logger(__name__)
router = APIRouter(tags=["apps"])


def _get_orchestrator() -> ContainerOrchestrator:
    raise NotImplementedError  # pragma: no cover


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@router.get(
    "/sessions/{session_id}/apps",
    response_model=AppList,
)
async def list_apps(
    session_id: str,
    user: UserInfo = Depends(get_current_user),
    orch: ContainerOrchestrator = Depends(_get_orchestrator),
):
    try:
        return await orch.list_apps(user.user_id, session_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post(
    "/sessions/{session_id}/apps/{app_name}/preview",
    response_model=AppInfo,
)
async def start_preview(
    session_id: str,
    app_name: str,
    user: UserInfo = Depends(get_current_user),
    orch: ContainerOrchestrator = Depends(_get_orchestrator),
):
    try:
        return await orch.start_preview(user.user_id, session_id, app_name)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post(
    "/sessions/{session_id}/apps/{app_name}/export",
)
async def export_app(
    session_id: str,
    app_name: str,
    user: UserInfo = Depends(get_current_user),
    orch: ContainerOrchestrator = Depends(_get_orchestrator),
):
    try:
        content = await orch.export_app(user.user_id, session_id, app_name)
        return Response(
            content=content,
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="{app_name}.zip"'
            },
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.delete(
    "/sessions/{session_id}/apps/{app_name}",
    status_code=204,
)
async def delete_app(
    session_id: str,
    app_name: str,
    user: UserInfo = Depends(get_current_user),
    orch: ContainerOrchestrator = Depends(_get_orchestrator),
):
    try:
        await orch.delete_app(user.user_id, session_id, app_name)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/sessions/{session_id}/apps/{app_name}/files")
async def list_files(
    session_id: str,
    app_name: str,
    user: UserInfo = Depends(get_current_user),
    orch: ContainerOrchestrator = Depends(_get_orchestrator),
):
    try:
        files = await orch.list_files(user.user_id, session_id, app_name)
        return {"files": files}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/sessions/{session_id}/apps/{app_name}/files/{file_path:path}")
async def read_file(
    session_id: str,
    app_name: str,
    file_path: str,
    user: UserInfo = Depends(get_current_user),
    orch: ContainerOrchestrator = Depends(_get_orchestrator),
):
    try:
        return await orch.read_file(user.user_id, session_id, app_name, file_path)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
