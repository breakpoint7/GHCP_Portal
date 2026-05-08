"""Authenticated preview proxy.

Browsers can't attach the Bearer token that ACA Dynamic Sessions requires
on every request to a session pool. This router proxies preview requests
through the Studio backend, which is already cookie-authenticated, and
adds the provider-specific auth headers (Bearer token + ?identifier= query
param for ACA, or a direct host-port URL for Docker).
"""

from __future__ import annotations

import re

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response, StreamingResponse

from app.services.session_manager import SessionManager
from app.telemetry import get_logger

logger = get_logger(__name__)
router = APIRouter(tags=["preview"])


# Shared HTTP client with connection pooling + keepalive. Vite dev mode
# fires dozens of small module requests per page load; reusing connections
# (and avoiding a TLS handshake to the ACA pool every time) is the single
# biggest win for preview latency.
_PROXY_LIMITS = httpx.Limits(
    max_keepalive_connections=64,
    max_connections=128,
    keepalive_expiry=60.0,
)
_proxy_client: httpx.AsyncClient | None = None


def _get_client() -> httpx.AsyncClient:
    global _proxy_client
    if _proxy_client is None:
        try:
            _proxy_client = httpx.AsyncClient(
                timeout=60,
                follow_redirects=False,
                limits=_PROXY_LIMITS,
                http2=True,
            )
        except ImportError:
            # h2 package not installed — fall back to HTTP/1.1 with pooling.
            _proxy_client = httpx.AsyncClient(
                timeout=60,
                follow_redirects=False,
                limits=_PROXY_LIMITS,
            )
    return _proxy_client


async def shutdown_proxy_client() -> None:
    global _proxy_client
    if _proxy_client is not None:
        await _proxy_client.aclose()
        _proxy_client = None


def _get_session_manager() -> SessionManager:  # pragma: no cover
    raise NotImplementedError


# Hop-by-hop headers must not be forwarded.
_HOP_HEADERS = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "host",
    "content-length",
}


@router.api_route(
    "/sessions/{session_id}/preview/{app_name}/{sub_path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
)
@router.api_route(
    "/sessions/{session_id}/preview/{app_name}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
)
async def proxy_preview(
    session_id: str,
    app_name: str,
    request: Request,
    sub_path: str = "",
    sm: SessionManager = Depends(_get_session_manager),
):
    # Look up the session across all users — the session_id itself is an
    # unguessable 12-char hex token and the iframe can't send X-User-Id.
    info = None
    for user_sessions in sm._sessions.values():
        if session_id in user_sessions:
            info = user_sessions[session_id]
            break
    if not info:
        raise HTTPException(status_code=404, detail="Session not found")

    sub = f"/{sub_path}" if sub_path else "/"
    query = request.url.query
    target_url, extra_headers = await sm._provider.build_preview_request(
        session_id, app_name, sub, query
    )

    fwd_headers = {
        k: v for k, v in request.headers.items() if k.lower() not in _HOP_HEADERS
    }
    fwd_headers.update(extra_headers)

    body = await request.body()

    client = _get_client()
    try:
        proxy_req = client.build_request(
            request.method, target_url, headers=fwd_headers, content=body
        )
        upstream = await client.send(proxy_req, stream=True)
    except Exception as exc:
        logger.exception("Preview proxy failed for %s/%s", session_id, app_name)
        raise HTTPException(status_code=502, detail=f"Preview upstream error: {exc}")

    resp_headers = {
        k: v for k, v in upstream.headers.items() if k.lower() not in _HOP_HEADERS
    }

    content_type = upstream.headers.get("content-type", "")
    needs_rewrite = any(
        ct in content_type for ct in ("text/html", "javascript")
    )

    prefix = f"/sessions/{session_id}/preview/{app_name}"

    if needs_rewrite:
        # Buffer and rewrite root-absolute URLs that Vite emits so the
        # browser fetches them through this proxy instead of the Studio root.
        try:
            raw = await upstream.aread()
        finally:
            await upstream.aclose()

        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            return Response(
                content=raw,
                status_code=upstream.status_code,
                headers=resp_headers,
                media_type=content_type,
            )

        # Rewrite quoted root-absolute paths: "/foo  →  "/sessions/.../preview/<app>/foo
        # Skip paths already prefixed and protocol-relative "//host" paths.
        pattern = re.compile(r'(?P<q>["\'`])/(?!/)(?!sessions/)')
        text = pattern.sub(lambda m: f'{m.group("q")}{prefix}/', text)
        # Also handle bare `from "/...` style after the quote rewrite already
        # covers it. Handle url(/...) in CSS:
        text = re.sub(r'url\(/(?!/)(?!sessions/)', f'url({prefix}/', text)

        new_body = text.encode("utf-8")
        resp_headers.pop("content-length", None)
        return Response(
            content=new_body,
            status_code=upstream.status_code,
            headers=resp_headers,
            media_type=content_type,
        )

    async def _stream():
        try:
            async for chunk in upstream.aiter_raw():
                yield chunk
        finally:
            await upstream.aclose()

    return StreamingResponse(
        _stream(),
        status_code=upstream.status_code,
        headers=resp_headers,
        media_type=upstream.headers.get("content-type"),
    )
