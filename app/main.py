"""FastAPI application entry point."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, HTTPException
from fastapi.staticfiles import StaticFiles

from app.config import ContainerProviderType, get_settings
from app.providers.base import ContainerProvider
from app.providers.docker_provider import DockerProvider
from app.providers.aca_provider import ACADynamicSessionsProvider
from app.routers import agent, apps, auth, preview, sessions, telemetry
from app.services.container_orchestrator import ContainerOrchestrator
from app.services.github_auth import GitHubAuth
from app.services.session_manager import SessionManager
from app.telemetry import setup_logging, get_logger, trace_id_var

logger = get_logger(__name__)


def _configure_azure_monitor() -> bool:
    """Wire up Azure Monitor / Application Insights if a connection string is set.

    Returns True if Azure Monitor was configured. Safe to call when the
    `azure-monitor-opentelemetry` package is missing or the connection string
    is unset \u2013 in either case it logs and returns False.
    """
    settings = get_settings()
    if not settings.applicationinsights_connection_string:
        return False
    try:
        from azure.monitor.opentelemetry import configure_azure_monitor
    except ImportError:
        logger.warning(
            "APPLICATIONINSIGHTS_CONNECTION_STRING is set but "
            "azure-monitor-opentelemetry is not installed; skipping App Insights wiring"
        )
        return False
    configure_azure_monitor(
        connection_string=settings.applicationinsights_connection_string,
    )
    logger.info("Azure Monitor / Application Insights telemetry enabled")
    return True


def _build_provider() -> ContainerProvider:
    settings = get_settings()
    if settings.container_provider == ContainerProviderType.ACA:
        return ACADynamicSessionsProvider()
    return DockerProvider()


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    _configure_azure_monitor()
    logger.info("Starting Copilot Studio – provider=%s", get_settings().container_provider.value)

    provider = _build_provider()
    gh_auth = GitHubAuth()
    sm = SessionManager(provider, gh_auth)
    orch = ContainerOrchestrator(sm)

    # Wire up dependency overrides so routers get the real instances
    app.dependency_overrides[sessions._get_session_manager] = lambda: sm
    app.dependency_overrides[agent._get_session_manager] = lambda: sm
    app.dependency_overrides[agent._get_orchestrator] = lambda: orch
    app.dependency_overrides[apps._get_orchestrator] = lambda: orch
    app.dependency_overrides[telemetry._get_orchestrator] = lambda: orch
    app.dependency_overrides[preview._get_session_manager] = lambda: sm
    app.dependency_overrides[auth._get_github_auth] = lambda: gh_auth

    yield

    logger.info("Shutting down Copilot Studio")
    await preview.shutdown_proxy_client()


app = FastAPI(
    title="Copilot Studio",
    description="Build React apps through natural language, powered by GitHub Copilot SDK.",
    version="0.1.0",
    lifespan=lifespan,
)


@app.middleware("http")
async def _stamp_trace_id(request: Request, call_next):
    """Bridge the active OTel span's trace id into our `trace_id_var` so
    structured stdout logs carry the same correlation id that Application
    Insights uses (operation_Id). When App Insights isn't configured the
    OTel API returns an invalid span and we fall back to a local UUID so
    logs are still correlatable across a single request.
    """
    try:
        from opentelemetry import trace as _otel_trace  # type: ignore[import-not-found]

        span = _otel_trace.get_current_span()
        ctx = span.get_span_context() if span else None
        if ctx and getattr(ctx, "is_valid", False) and ctx.trace_id:
            trace_id_var.set(format(ctx.trace_id, "032x"))
        else:
            from app.telemetry import new_trace_id
            trace_id_var.set(new_trace_id())
    except ImportError:
        from app.telemetry import new_trace_id
        trace_id_var.set(new_trace_id())
    return await call_next(request)


# ── Routers ──────────────────────────────────────────────────────────────────
app.include_router(auth.router)
app.include_router(sessions.router)
app.include_router(agent.router)
app.include_router(apps.router)
app.include_router(preview.router)
app.include_router(telemetry.router)


@app.get("/health")
async def health():
    settings = get_settings()
    return {
        "status": "ok",
        "provider": settings.container_provider.value,
        "available_providers": ["docker", "aca"],
    }


@app.get("/admin/sessions")
async def list_all_sessions():
    """List all tracked sessions across all users (for admin/management)."""
    sm = None
    for override_fn in app.dependency_overrides.values():
        try:
            result = override_fn()
            if isinstance(result, SessionManager):
                sm = result
                break
        except Exception:
            pass
    if not sm:
        return {"sessions": []}

    all_sessions = []
    for user_id, user_sessions in sm._sessions.items():
        for sid, info in user_sessions.items():
            all_sessions.append({
                "session_id": info.session_id,
                "user_id": info.user_id,
                "status": info.status.value,
                "agent_url": info.agent_url,
                "created_at": info.created_at.isoformat() if info.created_at else None,
            })
    return {"sessions": all_sessions}


@app.post("/provider")
async def set_provider(request: Request):
    """Switch the container provider at runtime."""
    body = await request.json()
    new_provider = body.get("provider", "").lower()
    if new_provider not in ("docker", "aca"):
        raise HTTPException(status_code=400, detail="provider must be 'docker' or 'aca'")

    settings = get_settings()
    if new_provider == settings.container_provider.value:
        return {"provider": new_provider, "changed": False}

    # Set env var BEFORE clearing cache so get_settings() picks it up
    import os
    os.environ["CONTAINER_PROVIDER"] = new_provider

    # Clear settings cache to force rebuild
    import app.config as config_module
    config_module._settings_cache = None

    # Rebuild provider, session manager, orchestrator
    provider = _build_provider()

    # Reuse existing github_auth
    gh_auth = None
    for override_fn in app.dependency_overrides.values():
        try:
            result = override_fn()
            if isinstance(result, GitHubAuth):
                gh_auth = result
                break
        except Exception:
            pass
    if not gh_auth:
        gh_auth = GitHubAuth()

    sm = SessionManager(provider, gh_auth)
    orch = ContainerOrchestrator(sm)

    app.dependency_overrides[sessions._get_session_manager] = lambda: sm
    app.dependency_overrides[agent._get_session_manager] = lambda: sm
    app.dependency_overrides[agent._get_orchestrator] = lambda: orch
    app.dependency_overrides[apps._get_orchestrator] = lambda: orch
    app.dependency_overrides[telemetry._get_orchestrator] = lambda: orch
    app.dependency_overrides[preview._get_session_manager] = lambda: sm
    app.dependency_overrides[auth._get_github_auth] = lambda: gh_auth

    logger.info("Switched provider to %s", new_provider)
    return {"provider": new_provider, "changed": True}


# ── Static frontend (must be last — catch-all mount) ────────────────────────
frontend_dir = Path(__file__).resolve().parent.parent / "frontend"
if frontend_dir.is_dir():
    app.mount("/", StaticFiles(directory=str(frontend_dir), html=True), name="frontend")
