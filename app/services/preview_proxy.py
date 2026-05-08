"""Reverse proxy helper for streaming worker app previews through the Studio."""

from __future__ import annotations

import httpx
from fastapi import Request
from fastapi.responses import StreamingResponse

from app.telemetry import get_logger

logger = get_logger(__name__)


async def proxy_preview(
    target_url: str, request: Request
) -> StreamingResponse:
    """Forward an incoming request to the worker app dev server and stream the response."""
    path = request.url.path
    query = str(request.url.query)
    url = f"{target_url}{path}"
    if query:
        url = f"{url}?{query}"

    client = httpx.AsyncClient(timeout=30)

    try:
        req = client.build_request(
            method=request.method,
            url=url,
            headers={
                k: v
                for k, v in request.headers.items()
                if k.lower() not in ("host", "connection")
            },
            content=await request.body(),
        )
        resp = await client.send(req, stream=True)

        return StreamingResponse(
            content=resp.aiter_bytes(),
            status_code=resp.status_code,
            headers=dict(resp.headers),
            background=None,
        )
    except Exception:
        await client.aclose()
        raise
