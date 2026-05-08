"""Agent / prompt relay router – forwards NL prompts to the container session agent."""

from __future__ import annotations

import json

import httpx
from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect

from app.routers.auth import UserInfo, get_current_user
from app.schemas.agent import PromptRequest, PromptResponse
from app.services.container_orchestrator import ContainerOrchestrator
from app.services.session_manager import SessionManager
from app.telemetry import get_logger

logger = get_logger(__name__)
router = APIRouter(tags=["agent"])


def _get_orchestrator() -> ContainerOrchestrator:
    raise NotImplementedError  # pragma: no cover


def _get_session_manager() -> SessionManager:
    raise NotImplementedError  # pragma: no cover


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@router.post(
    "/sessions/{session_id}/prompt",
    response_model=PromptResponse,
)
async def send_prompt(
    session_id: str,
    req: PromptRequest,
    user: UserInfo = Depends(get_current_user),
    orch: ContainerOrchestrator = Depends(_get_orchestrator),
):
    try:
        return await orch.send_prompt(user.user_id, session_id, req)
    except httpx.HTTPStatusError as exc:
        raise HTTPException(status_code=exc.response.status_code, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.websocket("/sessions/{session_id}/stream")
async def stream(
    websocket: WebSocket,
    session_id: str,
    sm: SessionManager = Depends(_get_session_manager),
):
    """WebSocket proxy – connects the browser to the session agent's stream."""
    await websocket.accept()

    # Identify user from query param or first message (simplified for POC)
    user_id = websocket.query_params.get("user_id", "anonymous")
    info = sm.get_session(user_id, session_id)
    if not info:
        await websocket.close(code=4004, reason="Session not found")
        return

    agent_ws_url = f"{info.agent_url.replace('http', 'ws')}/agent/stream"

    try:
        async with httpx.AsyncClient() as _:
            import websockets  # type: ignore[import-untyped]

            async with websockets.connect(agent_ws_url) as agent_ws:
                import asyncio

                async def forward_to_agent():
                    try:
                        while True:
                            data = await websocket.receive_text()
                            await agent_ws.send(data)
                    except WebSocketDisconnect:
                        pass

                async def forward_to_client():
                    try:
                        async for msg in agent_ws:
                            await websocket.send_text(
                                msg if isinstance(msg, str) else msg.decode()
                            )
                    except Exception:
                        pass

                await asyncio.gather(forward_to_agent(), forward_to_client())
    except Exception as exc:
        logger.exception("WebSocket stream error for session %s", session_id)
        await websocket.close(code=1011, reason=str(exc))
