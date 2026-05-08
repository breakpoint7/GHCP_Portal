# Copilot Studio POC — Architecture

## 1. Overview

Copilot Studio is a web application that enables users to build custom React web applications ("worker apps") through natural language interaction. The studio orchestrates isolated container sessions where the GitHub Copilot SDK generates and runs worker apps, providing live preview, iterative refinement, and export capabilities.

```
┌─────────────────────────────────────────────────────────────────┐
│                        End User (Browser)                       │
└──────────────────────────────┬──────────────────────────────────┘
                               │ HTTPS / WSS
┌──────────────────────────────▼──────────────────────────────────┐
│                     Copilot Studio Web App                      │
│                     (FastAPI + Static Frontend)                  │
│                                                                 │
│  ┌────────────┐ ┌──────────────┐ ┌───────────────┐ ┌────────┐  │
│  │ Auth       │ │ Session Mgr  │ │ Container     │ │Telemetry│  │
  │ (GitHub    │ │              │ │ Orchestrator  │ │& Logging│  │
  │  device    │ │              │ │  + Preview    │ │         │  │
  │  code)     │ │              │ │  Proxy        │ │         │  │
│  └────────────┘ └──────────────┘ └───────┬───────┘ └────────┘  │
└──────────────────────────────────────────┼──────────────────────┘
                                           │
                    ┌──────────────────────┼──────────────────────┐
                    │   Container Runtime Abstraction Layer       │
                    │   ┌─────────────┐  ┌─────────────────┐     │
                    │   │ Docker      │  │ ACA Dynamic     │     │
                    │   │ Provider    │  │ Sessions Provider│     │
                    │   └─────────────┘  └─────────────────┘     │
                    └──────────────────────┼──────────────────────┘
                                           │
          ┌────────────────────────────────┼────────────────────────────┐
          │              Container Session (per user session)           │
          │                                                            │
          │  ┌──────────────────┐  ┌─────────────────────────────────┐ │
          │  │ Session Agent    │  │ Worker App(s)                   │ │
          │  │ (API Sidecar)    │  │ ┌───────────┐ ┌───────────┐    │ │
          │  │                  │  │ │ App A     │ │ App B     │    │ │
          │  │ - Copilot SDK    │  │ │ (React)   │ │ (React)   │    │ │
          │  │ - Code Gen       │  │ │ :3001     │ │ :3002     │    │ │
          │  │ - Build/Serve    │  │ └───────────┘ └───────────┘    │ │
          │  │ - Telemetry      │  │                                 │ │
          │  │ :8080            │  │ Pre-cached: node_modules,      │ │
          │  └──────────────────┘  │ React template, common deps    │ │
          │                        └─────────────────────────────────┘ │
          └────────────────────────────────────────────────────────────┘
```

## 2. Components

### 2.1 Copilot Studio Web App

The main application the user interacts with. Built with **Python / FastAPI**.

| Responsibility | Details |
|---|---|
| **Authentication** | Per-user GitHub device-code OAuth flow; the Studio holds each user's GitHub token and forwards it to the container only when invoking the Copilot SDK |
| **Session Management** | Tracks each user's active container sessions and the worker apps within them |
| **Container Orchestration** | Creates, monitors, and tears down container sessions via the abstraction layer |
| **Natural Language Relay** | Accepts user prompts from the frontend, forwards them to the session agent inside the container, streams responses back |
| **Preview Proxy** | Reverse-proxies the worker app dev server running inside the container so the user can preview in-browser. Uses a pooled HTTP/2 client and rewrites root-absolute paths in HTML/JS so Vite assets resolve under the proxy prefix. |
| **Worker App Management** | List, switch, delete, and export worker apps; expose source files for the code viewer |
| **Telemetry Aggregation** | Collects structured logs and telemetry from both itself and container sessions |

**Key API surface (FastAPI routers):**

| Router | Endpoints |
|---|---|
| `auth` | `POST /auth/login` (start GitHub device flow), `GET /auth/me`, `POST /auth/logout` |
| `sessions` | `POST /sessions`, `GET /sessions`, `DELETE /sessions/{id}` |
| `agent` | `POST /sessions/{id}/prompt`, `WS /sessions/{id}/stream` |
| `apps` | `GET /sessions/{id}/apps`, `POST /sessions/{id}/apps/{app}/start`, `DELETE /sessions/{id}/apps/{app}`, `GET /sessions/{id}/apps/{app}/files`, `GET /sessions/{id}/apps/{app}/files/{path}` |
| `preview` | `ANY /sessions/{id}/preview/{app}/{sub_path:path}` (reverse proxy to worker app dev server) |
| `telemetry` | `GET /telemetry/sessions/{id}` |

### 2.2 Container Runtime Abstraction Layer

A provider-based abstraction that decouples orchestration logic from the underlying container technology.

```python
# Conceptual interface
class ContainerProvider(Protocol):
    async def create_session(self, user_id: str, config: SessionConfig) -> ContainerSession: ...
    async def destroy_session(self, session_id: str) -> None: ...
    async def exec_command(self, session_id: str, command: str) -> CommandResult: ...
    async def get_session_status(self, session_id: str) -> SessionStatus: ...
    async def get_session_url(self, session_id: str, port: int) -> str: ...
```

| Provider | Environment | Notes |
|---|---|---|
| **DockerProvider** | Local development | Uses Docker SDK for Python (`docker` package) to manage containers via Docker Desktop |
| **ACADynamicSessionsProvider** | Production / Scale | Uses Azure Container Apps Dynamic Sessions REST API for on-demand, serverless container allocation |

Switching providers is a configuration change (`CONTAINER_PROVIDER=docker` vs `CONTAINER_PROVIDER=aca`), no code changes required.

### 2.3 Container Session (Session Agent)

Each container session is an isolated environment that runs:

1. **Session Agent** — A lightweight API (Node.js or Python) that accepts commands from the Studio and orchestrates the Copilot SDK and worker app lifecycle inside the container.
2. **GitHub Copilot SDK** — Invoked by the session agent to generate and modify React code based on natural language instructions.
3. **Worker App Dev Server(s)** — `vite dev` or equivalent, serving the generated React app for live preview.

**Pre-baked container image contents:**

| Component | Purpose |
|---|---|
| Node.js 20 LTS | Runtime for Copilot SDK and React apps |
| npm / pnpm | Package management |
| React + Vite template | Scaffold new worker apps without downloading deps each time |
| `node_modules` cache | Pre-installed common dependencies (react, react-dom, vite, etc.) |
| Session Agent code | API to receive commands from the Studio |
| GitHub Copilot SDK | AI code generation |

**Session Agent API (runs inside container on :8080):**

| Endpoint | Purpose |
|---|---|
| `POST /agent/prompt` | Accept a natural language instruction along with a per-request GitHub token, scaffold the app if needed, invoke the Copilot SDK CLI, start the worker app's dev server |
| `WS /agent/stream` | Stream Copilot SDK output and build logs in real time |
| `GET /apps` | List worker apps in this session, including run state |
| `GET /apps/{name}/files` | List source files (tree) for the code viewer |
| `GET /apps/{name}/files/{path}` | Return source file contents for the code viewer |
| `POST /apps/{name}/start` / `POST /apps/{name}/stop` | Control dev server |
| `DELETE /apps/{name}` | Remove a worker app |
| `ANY /preview/{name}/*` | Reverse proxy to the worker app's local Vite dev server |
| `GET /health`, `GET /telemetry` | Health and structured logs |

The agent never persists the GitHub token — it sets `COPILOT_SDK_AUTH_TOKEN` only for the duration of a Copilot CLI subprocess invocation.

## 3. Data Flow

### 3.1 Create a Worker App

```
User                Studio App              Container Session
 │                      │                         │
 │  "Create a todo app" │                         │
 │─────────────────────>│                         │
 │                      │  POST /sessions         │
 │                      │  (if no active session)  │
 │                      │─────── create ──────────>│ (container starts)
 │                      │                         │
 │                      │  POST /agent/prompt     │
 │                      │  { "prompt": "..." }    │
 │                      │────────────────────────>│
 │                      │                         │── invoke Copilot SDK
 │                      │                         │── generate React code
 │                      │                         │── npm install & build
 │                      │   WS: stream progress   │
 │                      │<────────────────────────│
 │  stream to browser   │                         │
 │<─────────────────────│                         │
 │                      │                         │── start dev server :3001
 │                      │  preview URL            │
 │                      │<────────────────────────│
 │  show preview iframe │                         │
 │<─────────────────────│                         │
```

### 3.2 Refine a Worker App

```
User                Studio App              Container Session
 │                      │                         │
 │ "Add dark mode"      │                         │
 │─────────────────────>│                         │
 │                      │ POST /agent/prompt      │
 │                      │────────────────────────>│
 │                      │                         │── Copilot SDK modifies code
 │                      │                         │── Vite HMR auto-reloads
 │                      │   WS: stream progress   │
 │                      │<────────────────────────│
 │  preview auto-updates│                         │
 │<─────────────────────│                         │
```

### 3.3 Export a Worker App

```
User                Studio App              Container Session
 │                      │                         │
 │ "Export my app"       │                         │
 │─────────────────────>│                         │
 │                      │ POST /apps/{name}/export│
 │                      │────────────────────────>│
 │                      │                         │── tar/zip the project dir
 │                      │   binary stream         │
 │                      │<────────────────────────│
 │   file download      │                         │
 │<─────────────────────│                         │
```

## 4. Scaling: Local Docker → ACA Dynamic Sessions

| Concern | Local (Docker Desktop) | Production (ACA Dynamic Sessions) |
|---|---|---|
| Container creation | `docker run` via Docker SDK; first request to a session lazily starts a container | First request lazily allocates a session inside the pool |
| Networking | Port mapping on localhost; agent reachable on `http://localhost:{mapped_port}` | Single pool endpoint; all traffic carries `?identifier=<session_id>` and a Bearer token; only the agent's target port (8080) is externally addressable |
| Preview access | Studio proxy → `http://localhost:{host_port}/preview/{app}/...` | Studio proxy → `https://<pool>.azurecontainerapps.io/preview/{app}/...?identifier=<id>` with Bearer token |
| Session isolation | Separate containers, shared Docker network | Fully isolated serverless sessions |
| Scaling | Limited to local machine resources | Automatic horizontal scaling |
| Persistence | Docker volumes on local filesystem | Session-scoped ephemeral storage |
| Egress for Copilot SDK | Direct internet from container | Pool must be created with `--network-status EgressEnabled` so the Copilot CLI can reach `api.github.com` and `api.githubcopilot.com` |
| Auth (Studio → container) | Direct localhost — no auth required | Azure AD token for the `https://dynamicsessions.io/.default` scope, acquired via `DefaultAzureCredential` / managed identity |
| Auth (user → Studio) | GitHub device-code OAuth | Same |

**Design decisions that ensure portability:**

1. All container interaction goes through the `ContainerProvider` abstraction — never call Docker or ACA APIs directly from business logic.
2. The session agent inside the container exposes the same HTTP API regardless of where it runs.
3. Preview URLs are resolved through the provider (`get_session_url`), not hard-coded.
4. Configuration is environment-driven (env vars / `.env`), not code-driven.

## 5. Authentication & Authorization

Two independent auth flows operate side-by-side:

**User → Studio (GitHub device-code OAuth)**

```
Browser ──► POST /auth/login ──► Studio returns user_code + verification_uri
User visits github.com/login/device, enters the code, approves the GitHub OAuth app
Studio polls GitHub, receives an access token, stores it in-memory keyed by user_id
Subsequent browser requests carry the user_id (via cookie / X-User-Id header)
```

The Studio uses each user's GitHub token only to authenticate the Copilot SDK on that user's behalf. Tokens are forwarded per-request to the container agent and never written to disk.

**Studio → Container (depends on provider)**

- **Docker**: no auth — the agent is bound to localhost on a private port mapping.
- **ACA Dynamic Sessions**: every call carries an Azure AD Bearer token (`https://dynamicsessions.io/.default` scope) plus an `?identifier=<session_id>` query param. Locally the Studio uses `DefaultAzureCredential`; in Azure it uses a managed identity with the *Azure ContainerApps Session Executor* role on the pool.

**Browser → Worker app preview (reverse proxy)**

The browser cannot present the ACA Bearer token, so the Studio reverse-proxies preview traffic. See § 9 for details.

- Each session is scoped to a single authenticated user, but session IDs are unguessable (12-char hex) and the preview proxy looks up sessions by ID alone (so iframe asset requests work without auth headers).

## 6. Telemetry & Debugging

Structured logging is emitted at every layer for full end-to-end traceability.

| Layer | What is logged | Transport |
|---|---|---|
| **Studio App** | API requests, session lifecycle events, orchestration decisions, errors | Structured JSON logs (stdout), OpenTelemetry spans |
| **Container Session Agent** | Copilot SDK invocations, prompts sent, code changes made, build output, dev server status | Structured JSON logs, forwarded to Studio via `/telemetry` endpoint |
| **Worker App Dev Server** | Build warnings/errors, HMR events | Captured by session agent, included in telemetry |

**Correlation:** Every request from the user carries a `trace_id` that propagates from Studio → Container → Copilot SDK calls, enabling end-to-end tracing.

**Local debugging:** Studio app logs to console with configurable log levels. Container logs are accessible via `docker logs` or streamed through the telemetry endpoint.

**Production:** OpenTelemetry export to Azure Monitor / Application Insights for dashboards and alerting.

## 7. Project Structure

```
GHCP_Portal/
├── .github/
│   └── copilot-instructions.md
├── docs/
│   └── architecture.md              ← this file
├── app/                              ← Studio Web App (FastAPI)
│   ├── main.py                       ← FastAPI entry point + lifespan wiring
│   ├── config.py                     ← Environment config
│   ├── telemetry.py                  ← Structured logging setup
│   ├── routers/
│   │   ├── auth.py                   ← GitHub device-code login + user lookup
│   │   ├── sessions.py               ← Session/container lifecycle
│   │   ├── agent.py                  ← NL prompt relay + WebSocket streaming
│   │   ├── apps.py                   ← Worker app list / files / lifecycle
│   │   ├── preview.py                ← Authenticated reverse proxy for previews
│   │   └── telemetry.py              ← Debug/telemetry endpoints
│   ├── services/
│   │   ├── session_manager.py        ← Session state and lifecycle (in-memory)
│   │   ├── container_orchestrator.py ← High-level container ops
│   │   ├── github_auth.py            ← GitHub device-code OAuth manager
│   │   └── preview_proxy.py          ← (helpers used by preview router)
│   ├── providers/
│   │   ├── base.py                   ← ContainerProvider protocol
│   │   ├── docker_provider.py        ← Docker Desktop implementation
│   │   └── aca_provider.py           ← ACA Dynamic Sessions implementation
│   └── schemas/
│       ├── sessions.py               ← Session request/response models
│       ├── apps.py                   ← Worker app models
│       └── agent.py                  ← Prompt/response models
├── container/                        ← Container image source
│   ├── Dockerfile                    ← Session container image
│   ├── agent/                        ← Session agent (runs inside container)
│   │   ├── server.js                 ← Agent HTTP/WS API + /preview proxy
│   │   ├── copilot_bridge.js         ← Copilot SDK CLI integration
│   │   ├── app_manager.js            ← Worker app scaffolding + dev servers
│   │   ├── telemetry.js              ← In-container telemetry
│   │   └── package.json
│   └── template/                     ← Pre-baked React + Vite app template
│       ├── package.json
│       ├── vite.config.js            ← `allowedHosts: true` so the proxy works
│       ├── index.html
│       └── src/
├── frontend/                         ← Studio UI (static, served by FastAPI)
│   ├── index.html
│   ├── studio.js                     ← Main studio interface
│   └── styles.css
├── scripts/                          ← Operational helpers
│   ├── deploy-aca.ps1                ← Build image, create/update ACA pool
│   ├── manage-sessions.ps1
│   └── check-aca-telemetry.ps1
├── tests/
│   ├── test_sessions.py
│   ├── test_agent.py
│   └── test_providers.py
├── Dockerfile.studio                 ← Image for the Studio app itself
├── docker-compose.yml                ← Local dev: Studio + Docker provider
├── requirements.txt
└── .env.example
```

## 8. Key Design Constraints

1. **All Copilot SDK usage must be officially supported and documented** — no reverse-engineered or undocumented APIs.
2. **All AI/code-gen work happens inside containers** — the Studio app never runs the Copilot SDK directly.
3. **Container provider is swappable** — Docker for local dev, ACA Dynamic Sessions for production, same code paths.
4. **Worker apps are always React** — the container template is React + Vite.
5. **Session isolation** — each user session gets its own container; no shared state between sessions.
6. **Stateless Studio** — the Studio app itself holds no generated code; all artifacts live inside the container session (with optional persistence to external storage for durability).

## 9. Preview & Code Views — How Studio and Container Collaborate

The Studio's right-hand panel shows two views of each worker app: a **live preview** (the running React app) and a **code view** (read-only file tree + contents). Both are produced by routing browser traffic through the Studio to the session agent inside the container, but they take different paths.

### 9.1 The trust problem

Worker apps run on a Vite dev server inside an isolated container. The browser cannot reach that dev server directly:

- In **Docker** mode the container's port is bound to a random `localhost:N` that's reachable from the host but the iframe still needs auth-aware routing through the Studio.
- In **ACA Dynamic Sessions** mode the only externally reachable endpoint is the pool's FQDN, every request must carry an Azure AD Bearer token, and the target session is selected by the `?identifier=<session_id>` query param. Browsers cannot present that token.

So the Studio acts as a single authenticated entry point: `/sessions/{session_id}/preview/{app_name}/...`. Everything the iframe loads — HTML, JS modules, CSS, images — comes through that prefix.

### 9.2 Live preview path

```
Browser iframe                Studio (FastAPI)             Container Agent (:8080)         Worker App (Vite)
      │                              │                              │                              │
      │ GET /sessions/{id}/preview/  │                              │                              │
      │     {app}/                   │                              │                              │
      │─────────────────────────────▶│                              │                              │
      │                              │ provider.build_preview_request(id, app, sub, query)         │
      │                              │   • Docker: http://localhost:{host_port}/preview/{app}/    │
      │                              │   • ACA:    {pool}/preview/{app}/?identifier={id}          │
      │                              │             + Authorization: Bearer <AAD>                  │
      │                              │─────────────────────────────▶│                              │
      │                              │                              │ /preview/{app}/* matches    │
      │                              │                              │ proxyToApp(app, rest)        │
      │                              │                              │─────────────────────────────▶│
      │                              │                              │   index.html                 │
      │                              │                              │◀─────────────────────────────│
      │                              │◀─────────────────────────────│                              │
      │                              │ rewrite root-absolute paths  │                              │
      │                              │   "/@vite/client" →          │                              │
      │                              │   "/sessions/{id}/preview/   │                              │
      │                              │    {app}/@vite/client"       │                              │
      │ rewritten HTML               │                              │                              │
      │◀─────────────────────────────│                              │                              │
      │                                                                                            │
      │ ... browser then issues subsequent requests for /@vite/client, /src/main.jsx, etc.        │
      │     all of which the iframe sees as "/sessions/{id}/preview/{app}/..." and re-enters     │
      │     the same proxy. Studio reuses one pooled HTTP/2 client so dozens of small ESM        │
      │     module fetches multiplex over a single connection.                                    │
```

Three pieces have to cooperate:

| Layer | Responsibility |
|---|---|
| **Studio `app/routers/preview.py`** | Authenticates the request implicitly by *session id* (12-char hex, unguessable); calls the provider to build a target URL with the right auth; streams the upstream response back; for `text/html` and JS responses, **rewrites root-absolute paths** so the iframe re-enters the proxy on subsequent fetches. |
| **Provider `build_preview_request`** | Returns `(target_url, headers)` so the proxy stays oblivious to provider details — Docker returns a localhost URL with no headers; ACA returns the pool URL with `?identifier=…` and a Bearer token. |
| **Container agent (`container/agent/server.js`)** | Exposes `app.all(/^\/preview\/([^/]+)(\/.*)?$/, …)` which forwards into `127.0.0.1:{appPort}` (the Vite dev server). |
| **Vite (`container/template/vite.config.js`)** | Configured with `server.allowedHosts: true` and `server.cors: true` so it accepts the proxied Host header. HMR is disabled because WebSocket upgrades are not supported through the ACA proxy. |

Notes on the path rewrite: Vite emits absolute URLs like `"/@vite/client"` and `"/src/main.jsx"`. Without rewriting they would resolve at the Studio root and 404. The proxy buffers HTML/JS responses, regex-rewrites quoted root-absolute paths and `url(/...)` tokens to include the `/sessions/{id}/preview/{app}/` prefix, then re-emits them. Non-text responses (images, JSON) stream through unmodified.

### 9.3 Code view path

The code view is a separate, simpler path. It uses ordinary authenticated Studio APIs — there is no proxying involved:

```
Browser           Studio                              Container Agent
   │                │                                       │
   │ GET /sessions/{id}/apps/{app}/files                    │
   │───────────────▶│                                       │
   │                │ GET /apps/{app}/files                 │
   │                │──────────────────────────────────────▶│
   │                │                                       │ walk app workdir,
   │                │                                       │ return tree JSON
   │                │◀──────────────────────────────────────│
   │ tree JSON      │                                       │
   │◀───────────────│                                       │
   │                                                        │
   │ user clicks src/App.jsx                                │
   │ GET /sessions/{id}/apps/{app}/files/src/App.jsx       │
   │───────────────▶│ GET /apps/{app}/files/src/App.jsx    │
   │                │──────────────────────────────────────▶│
   │                │                                       │ read file contents
   │                │◀──────────────────────────────────────│
   │ file body      │                                       │
   │◀───────────────│                                       │
```

Because these calls originate from the Studio frontend (not an iframe), they carry the user's session/cookie auth and use the regular `apps` router. Path traversal is prevented inside the agent (the requested path must resolve under the worker app's workdir).

### 9.4 Why the two views need different mechanisms

| | Preview view | Code view |
|---|---|---|
| Browser context | `<iframe src="/sessions/.../preview/...">` — cannot send custom auth headers, follows links/scripts on its own | Studio's own JS (fetch with cookie/X-User-Id) |
| Traffic shape | Many small HTTP requests for ESM modules, CSS, images, plus the initial HTML; needs full-fidelity proxying | Two REST calls: list tree + fetch one file |
| Identity carried | Session id in URL only (the iframe and its descendants can't be trusted to send headers) | Full Studio user auth |
| Content rewriting | Required (Vite emits root-absolute paths) | None (read-only file bytes returned as-is) |
| Underlying transport | Pooled HTTP/2 reverse proxy (`httpx.AsyncClient`) | Plain JSON REST |

This split keeps the preview proxy narrow (one router, one provider hook, no business logic) while letting the code view stay a thin pass-through over the agent's filesystem APIs.
