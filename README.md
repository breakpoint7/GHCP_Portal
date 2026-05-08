# Copilot Studio — Containerized GitHub Copilot SDK Orchestration

> ⚠️ **Experimental / "what's possible" project.** This is a working proof-of-concept exploring how the GitHub Copilot SDK can be driven autonomously from inside a container to build real applications on a user's behalf. It's not a polished product — expect rough edges, and treat it as a starting point for ideas rather than something production-ready.

## What this is

Copilot Studio is a small web application that demonstrates how to **automate the GitHub Copilot SDK inside an isolated container** to orchestrate end-to-end app creation from a natural-language prompt. A user types something like *"build me a to-do app with dark mode"*, and a sandboxed container spins up, runs an agentic Copilot session that scaffolds, codes, and serves a working React app, then streams a live preview back to the browser.

The interesting part isn't the React apps it builds — it's the **orchestration pattern**: how to safely give an AI agent its own filesystem, shell, and dev server without letting it touch yours, and how to wire that up across two very different runtimes:

| Runtime | What it is | When you'd use it |
|---|---|---|
| **Local Docker** | Each session is a container on your machine, on a shared bridge network | Local dev, demos, single-machine experiments |
| **Azure Container Apps Dynamic Sessions** | Each session is an ephemeral, hyper-isolated Hyper-V container in a managed pool | Multi-tenant / cloud / shared deployments |

A pluggable `ContainerProvider` interface keeps the rest of the app identical between the two — the FastAPI orchestrator doesn't know or care which one is in use.

## What it actually does

1. **Authenticates** the user via GitHub OAuth (device flow) so the Copilot SDK inside the container has the user's own token to call the model.
2. **Provisions a session container** (Docker locally or an ACA Dynamic Session in the cloud) running a small Node.js "session agent."
3. The session agent boots the **GitHub Copilot SDK** with lifecycle hooks (`onSessionStart`, `onPreToolUse`, `onPostToolUse`, `onSessionEnd`, `onErrorOccurred`) that capture an audit trail of every prompt, tool call, file edit, and error.
4. The Copilot agent **autonomously scaffolds and builds** a React app inside the container — running `npm install`, editing `App.jsx`, starting Vite, etc.
5. The Studio's FastAPI backend **proxies the running app's preview** back through the browser via a path-rewriting HTTP/2 reverse proxy, so users see their app at `https://studio/sessions/{id}/preview/{app}/` with no port juggling.
6. Telemetry and audit events stream back to a debug panel in the UI, and (when configured) to **Azure Application Insights** for queryable logs, traces, dependencies, and exceptions.

## Architecture at a glance

```
   Browser                 FastAPI Studio                Container Session
 ┌─────────┐          ┌─────────────────────┐         ┌──────────────────────┐
 │  React  │  HTTP    │  /sessions          │  HTTP   │  Express agent       │
 │  studio │ ───────▶ │  /agent             │ ──────▶ │  + Copilot SDK       │
 │  +      │          │  /preview (proxy)   │         │  + Vite worker app   │
 │  iframe │ ◀─────── │  /telemetry         │ ◀────── │  + telemetry bus     │
 └─────────┘          └──────────┬──────────┘         └──────────────────────┘
                                 │
                       ┌─────────▼─────────┐
                       │ ContainerProvider │
                       │  ┌────┬────────┐  │
                       │  │Docker│ ACA  │  │
                       │  └────┴────────┘  │
                       └───────────────────┘
```

Full architecture, sequence diagrams, and component breakdowns live in [docs/architecture.md](docs/architecture.md).

## Repository layout

```
app/                    FastAPI backend
  routers/              HTTP/WebSocket endpoints (sessions, agent, apps, preview, telemetry, auth)
  providers/            ContainerProvider implementations (docker, aca)
  services/             SessionManager, ContainerOrchestrator, GitHubAuth
  schemas/              Pydantic request/response models
  telemetry/            Structured logging + OTel trace_id bridging
  config.py             12-factor settings loaded from env
  main.py               App lifespan, App Insights wiring, dependency injection
container/              The session container image
  agent/                Node.js Express server, Copilot SDK bridge, app manager, telemetry
  template/             Pre-baked Vite + React scaffold copied into each new app
  Dockerfile
frontend/               Vanilla-JS Studio UI (no build step)
scripts/                Deploy / teardown / management helpers (PowerShell + bash)
docs/                   Architecture, setup, observability, getting started
tests/                  Pytest suite
docker-compose.yml      Local dev stack (Studio + shared network)
Dockerfile.studio       Image for the FastAPI Studio app
```

## Getting started

### Local (Docker)

Quickest path to seeing it work:

```powershell
# Prereqs: Python 3.11+, Docker Desktop, a GitHub OAuth App client ID
copy .env.example .env
# edit .env: set GITHUB_OAUTH_CLIENT_ID

python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# Build the session container image once
docker build -t ghcp-session-agent:latest ./container

# Run the studio
uvicorn app.main:app --reload --reload-dir app --reload-dir frontend
```

Then open <http://localhost:8000>, sign in with GitHub, and create a session. Full walkthrough in [docs/gettingstarted.md](docs/gettingstarted.md).

### Azure (ACA Dynamic Sessions)

```powershell
.\scripts\deploy-aca.ps1 -GitHubOAuthClientId "Ov23li..."
```

This provisions:

- Resource group + ACR + Container Apps Environment + Log Analytics workspace
- A **Dynamic Sessions pool** running the session agent image
- The Studio FastAPI app as a Container App, with managed identity granted on the pool
- An **Application Insights** resource linked to the workspace, with the connection string injected into the Studio app

Full ACA walkthrough (incl. RBAC, OAuth callback URLs, pool sizing) is in [docs/azuresetup.md](docs/azuresetup.md).

## Observability

When `APPLICATIONINSIGHTS_CONNECTION_STRING` is set, the FastAPI side auto-instruments and ships **requests, dependencies, exceptions, and structured logs** to App Insights. Container session stdout lands in Log Analytics under the `AppEnvSessionConsoleLogs_CL` table, queryable by `SessionIdentifier_s`. Sample KQL queries, hooks, and the audit-log schema are documented in [docs/observability.md](docs/observability.md).

## Things that work, things that don't, things to watch

**Works**:

- End-to-end app creation under both providers
- Live preview proxy with HTTP/2 keep-alive and root-relative path rewriting
- Per-session GitHub token (each user uses their own Copilot entitlement)
- Telemetry / audit log streaming to the Studio UI
- Distributed tracing into App Insights for the Studio app
- Idempotent deploy / teardown scripts (PowerShell + bash)

**Known rough edges**:

- ACA Dynamic Sessions does not expose WebSockets to the agent, so the Studio falls back to **polling** the `/telemetry` endpoint every ~1.5s for live updates. Works, but not as snappy as the Docker WebSocket path.
- The container session agent itself is **not** instrumented for App Insights yet — its logs reach Log Analytics via stdout, but there's no distributed-trace continuity from Studio → agent → Copilot SDK. Possible follow-up.
- The audit log lives in-memory inside the agent and is lost on container recycle. For real compliance use you'd forward it to durable storage in `onSessionEnd`.
- DefaultAzureCredential locally falls all the way through to Azure CLI auth, which adds ~2s per token acquisition. The orchestrator caches the token for ~1h to avoid the thrash.
- This is "what's possible," not "what's hardened" — there's no rate limiting, no per-user resource quota enforcement beyond what ACA's pool provides, and the auth model is intentionally simple.

## Why this is interesting

The GitHub Copilot SDK is normally something you embed in an editor or CLI. Wrapping it inside a container with its own filesystem and shell, then exposing that container's *output* back through a reverse-proxied dev server, turns it into something closer to a remote build agent. ACA Dynamic Sessions adds the ability to give every user their own hyper-isolated VM-backed sandbox at sub-second startup, with no per-user infra to manage. Put together, you get a pattern for building "AI does the work, the user watches it happen live" experiences without giving the AI any access to anything you care about.

This repo is a working sketch of that pattern. Take it apart, fork it, replace pieces, prove me wrong about things — that's the whole point.

## Screenshot Example
![alt text](image.png)
## Documentation

| Doc | What's in it |
|---|---|
| [docs/architecture.md](docs/architecture.md) | Full system architecture, sequence diagrams, project structure, request flows |
| [docs/gettingstarted.md](docs/gettingstarted.md) | Local Docker quickstart, GitHub OAuth setup, troubleshooting |
| [docs/azuresetup.md](docs/azuresetup.md) | ACA deployment walkthrough, RBAC, pool config, monitoring |
| [docs/observability.md](docs/observability.md) | Telemetry layers, audit hooks, App Insights / Log Analytics queries |

## License

MIT — do whatever you want with it. No warranty, no SLA, no promises.
