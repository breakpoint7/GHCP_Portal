"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from enum import Enum
from functools import lru_cache

from dotenv import load_dotenv


class ContainerProviderType(str, Enum):
    DOCKER = "docker"
    ACA = "aca"


@dataclass(frozen=True)
class Settings:
    # General
    app_name: str = "Copilot Studio"
    debug: bool = False
    log_level: str = "INFO"

    # Auth – Entra ID
    entra_tenant_id: str = ""
    entra_client_id: str = ""
    entra_client_secret: str = ""
    entra_authority: str = ""

    # Container provider
    container_provider: ContainerProviderType = ContainerProviderType.DOCKER

    # Docker provider settings
    docker_image: str = "ghcp-session-agent:latest"
    docker_network: str = "ghcp_network"
    docker_agent_port: int = 8080
    docker_preview_port_range_start: int = 3001

    # ACA Dynamic Sessions settings
    aca_subscription_id: str = ""
    aca_resource_group: str = ""
    aca_session_pool_name: str = ""
    aca_endpoint: str = ""
    aca_managed_identity_client_id: str = ""

    # GitHub Copilot SDK
    github_token: str = ""
    github_oauth_client_id: str = ""

    # Preview proxy
    preview_proxy_timeout: int = 30

    # Telemetry
    otel_exporter_endpoint: str = ""
    applicationinsights_connection_string: str = ""


_settings_cache: Settings | None = None


_dotenv_loaded = False


def get_settings() -> Settings:
    """Build settings from environment variables. Cached after first call."""
    global _settings_cache, _dotenv_loaded
    if _settings_cache is not None:
        return _settings_cache
    # Only load .env on first call; after that, os.environ is the source of truth
    if not _dotenv_loaded:
        load_dotenv(override=True)
        _dotenv_loaded = True
    _settings_cache = Settings(
        app_name=os.getenv("APP_NAME", "Copilot Studio"),
        debug=os.getenv("DEBUG", "false").lower() == "true",
        log_level=os.getenv("LOG_LEVEL", "INFO"),
        entra_tenant_id=os.getenv("ENTRA_TENANT_ID", ""),
        entra_client_id=os.getenv("ENTRA_CLIENT_ID", ""),
        entra_client_secret=os.getenv("ENTRA_CLIENT_SECRET", ""),
        entra_authority=os.getenv(
            "ENTRA_AUTHORITY",
            f"https://login.microsoftonline.com/{os.getenv('ENTRA_TENANT_ID', '')}",
        ),
        container_provider=ContainerProviderType(
            os.getenv("CONTAINER_PROVIDER", "docker").lower()
        ),
        docker_image=os.getenv("DOCKER_IMAGE", "ghcp-session-agent:latest"),
        docker_network=os.getenv("DOCKER_NETWORK", "ghcp_network"),
        docker_agent_port=int(os.getenv("DOCKER_AGENT_PORT", "8080")),
        docker_preview_port_range_start=int(
            os.getenv("DOCKER_PREVIEW_PORT_RANGE_START", "3001")
        ),
        aca_subscription_id=os.getenv("ACA_SUBSCRIPTION_ID", ""),
        aca_resource_group=os.getenv("ACA_RESOURCE_GROUP", ""),
        aca_session_pool_name=os.getenv("ACA_SESSION_POOL_NAME", ""),
        aca_endpoint=os.getenv("ACA_ENDPOINT", ""),
        aca_managed_identity_client_id=os.getenv("ACA_MANAGED_IDENTITY_CLIENT_ID", ""),
        github_token=os.getenv("GITHUB_TOKEN", ""),
        github_oauth_client_id=os.getenv("GITHUB_OAUTH_CLIENT_ID", ""),
        preview_proxy_timeout=int(os.getenv("PREVIEW_PROXY_TIMEOUT", "30")),
        otel_exporter_endpoint=os.getenv("OTEL_EXPORTER_ENDPOINT", ""),
        applicationinsights_connection_string=os.getenv(
            "APPLICATIONINSIGHTS_CONNECTION_STRING", ""
        ),
    )
    return _settings_cache
