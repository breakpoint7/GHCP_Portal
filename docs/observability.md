# Observability Guide — Copilot Studio

This document describes the observability, telemetry, and auditing capabilities built into Copilot Studio and how to use them for debugging, compliance, and monitoring.

## Overview

Observability is implemented at three layers, each providing different levels of detail:

```
┌─────────────────────────────────────────────────────────┐
│                    Studio Web App                       │
│  Structured JSON logs (stdout)                          │
│  API requests, session lifecycle, orchestration         │
└────────────────────────┬────────────────────────────────┘
                         │
┌────────────────────────▼────────────────────────────────┐
│              Container Session Agent                    │
│                                                         │
│  ┌───────────────────────────────────────────────────┐  │
│  │ 1. OpenTelemetry (SDK built-in)                   │  │
│  │    Distributed traces for every session, message,  │  │
│  │    and tool call from the Copilot CLI              │  │
│  ├───────────────────────────────────────────────────┤  │
│  │ 2. Session Hooks (auditing & compliance)          │  │
│  │    Structured audit log capturing prompts,         │  │
│  │    tool calls, file changes, errors, metrics       │  │
│  ├───────────────────────────────────────────────────┤  │
│  │ 3. Streaming Events (real-time)                   │  │
│  │    Response deltas, reasoning chain-of-thought,    │  │
│  │    tool execution progress                         │  │
│  └───────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────┘
```

---

## 1. OpenTelemetry — Distributed Tracing

The Copilot CLI SDK has built-in OpenTelemetry support. The `CopilotClient` is configured with a `telemetry` object that exports traces automatically.

### How it works

- The SDK emits spans for every session creation, message send, and tool invocation
- Message content is captured (`captureContent: true`) for full traceability
- Traces are correlated across the SDK → CLI boundary using W3C Trace Context propagation

### Configuration

Controlled by two environment variables passed into the container:

| Env Var | Default | Description |
|---|---|---|
| `OTEL_EXPORTER_ENDPOINT` | *(empty)* | OTLP HTTP endpoint (e.g., `http://localhost:4318`) |
| `OTEL_TRACE_FILE` | `/workspace/.copilot-traces.jsonl` | File path for JSON-lines trace output (used when no OTLP endpoint is set) |

**When `OTEL_EXPORTER_ENDPOINT` is set** — traces are exported via OTLP HTTP to your collector (Jaeger, Azure Monitor, Grafana Tempo, etc.).

**When not set** — traces are written to a JSON-lines file inside the container, accessible via the file browsing API or `docker cp`.

### Connecting to Jaeger (local development)

```powershell
# Start Jaeger with OTLP ingestion
docker run -d --name jaeger \
  -p 16686:16686 \
  -p 4318:4318 \
  jaegertracing/jaeger:latest

# Set the endpoint in your .env (passed to containers)
OTEL_EXPORTER_ENDPOINT=http://host.docker.internal:4318
```

Then open [http://localhost:16686](http://localhost:16686) to view traces.

### Connecting to Azure Monitor (production)

Set `APPLICATIONINSIGHTS_CONNECTION_STRING` in the Studio app's environment and `OTEL_EXPORTER_ENDPOINT` to the Application Insights OTLP ingestion endpoint.

### What the traces show

Each trace contains spans for:
- `session.create` — session initialization
- `session.send` — user prompt dispatch
- `tool.execute` — each tool invocation (file reads, writes, shell commands)
- `model.call` — LLM inference calls
- `session.idle` — session completion

---

## 2. Session Hooks — Audit Log

The Copilot SDK session is created with lifecycle hooks that capture a structured audit trail of everything the agent does.

### Hooks registered

| Hook | What it captures |
|---|---|
| `onSessionStart` | Session ID, app name, working directory, trigger source |
| `onUserPromptSubmitted` | Full prompt text, timestamp |
| `onPreToolUse` | Tool name, arguments, tracks file modifications |
| `onPostToolUse` | Tool name, result length (not full content for efficiency) |
| `onSessionEnd` | Session duration, total prompts, total tool calls, list of files modified |
| `onErrorOccurred` | Error context, message, whether recoverable; auto-retries transient model errors |

### Audit log format

Each entry is a JSON object:

```json
{
  "timestamp": 1714934100000,
  "event": "tool_call",
  "sessionId": "8c07bef7-c8f4-4ec9-9cbf-762133c24d5d",
  "app_name": "create-a-to-do-app",
  "toolName": "edit_file",
  "toolArgs": {
    "path": "/workspace/create-a-to-do-app/src/App.jsx",
    "content": "..."
  }
}
```

### Session metrics

Metrics are tracked per Copilot session and include:

| Metric | Description |
|---|---|
| `duration_sec` | How long the session has been active |
| `prompts` | Number of user prompts processed |
| `toolCalls` | Number of tool invocations |
| `filesModified` | List of file paths written or edited by the agent |

---

## 3. Streaming Events — Real-Time Observability

The session agent subscribes to streaming events from the Copilot SDK and forwards them through two channels:

### Events captured

| Event | Data | Description |
|---|---|---|
| `assistant.message_delta` | `deltaContent` (text chunk) | Incremental response text as it's generated |
| `assistant.reasoning_delta` | `deltaContent` (text chunk) | Chain-of-thought reasoning chunks (model-dependent) |
| `assistant.reasoning` | `content` (full text) | Complete reasoning output |
| `assistant.message` | `content` (full text) | Complete response message |
| `tool.execution_start` | Tool name, args | Tool invocation beginning |
| `tool.execution_complete` | Tool name, result | Tool invocation finished |

### Delivery channels

1. **Telemetry log** — all events are recorded in the session agent's structured log (accessible via `/telemetry`)
2. **WebSocket** — events are streamed in real time to the Studio frontend via the `/sessions/{id}/stream` WebSocket, which proxies them to the browser

---

## API Endpoints

### Studio API (FastAPI)

| Endpoint | Description |
|---|---|
| `GET /telemetry/sessions/{id}` | Full telemetry log from the session agent |
| `GET /telemetry/sessions/{id}/audit` | Structured audit trail (prompts, tool calls, errors) |
| `GET /telemetry/sessions/{id}/metrics` | Live session metrics (duration, counts, files) |
| `WS /sessions/{id}/stream` | Real-time WebSocket stream of all events |

### Container Agent API (internal)

| Endpoint | Description |
|---|---|
| `GET /telemetry` | Raw telemetry entries |
| `GET /telemetry/audit` | Audit log from hooks |
| `GET /telemetry/metrics` | Per-session metrics |

---

## Studio App Logging

The FastAPI Studio app emits structured JSON logs to stdout with the following fields:

```json
{
  "timestamp": "2026-05-05 15:55:02,088",
  "level": "INFO",
  "logger": "app.services.session_manager",
  "message": "Created session 30ff33eadeeb for user 26799308",
  "trace_id": "a1b2c3d4e5f6"
}
```

### Log levels

| Level | What's logged |
|---|---|
| `DEBUG` | HTTP requests, Docker API calls, WebSocket frames |
| `INFO` | Session lifecycle, container start/stop, auth events |
| `WARNING` | Missing config, deprecations |
| `ERROR` | Failed operations, container crashes |

Configure via `LOG_LEVEL` in `.env`.

### Trace ID propagation

Every user request generates a `trace_id` (via `app.telemetry.trace_id_var`) that propagates from Studio → Container → Copilot SDK, enabling end-to-end correlation.

---

## Frontend Telemetry Panel

The Studio UI includes a collapsible **Telemetry / Debug** panel at the bottom of the page that displays:

- WebSocket events in real time (streaming deltas, tool calls)
- Structured JSON for each event

This is useful for quick debugging without opening API endpoints or container logs.

---

## Viewing Container Logs Directly

For deep debugging, access container logs via Docker:

```powershell
# Stream logs from a running session container
docker logs -f ghcp-session-<session_id>

# Copy the OTel trace file from the container
docker cp ghcp-session-<session_id>:/workspace/.copilot-traces.jsonl ./traces.jsonl
```

---

## Example: Full Observability Stack (Local)

Run a complete local observability stack with Jaeger for traces:

```yaml
# Add to docker-compose.yml
services:
  jaeger:
    image: jaegertracing/jaeger:latest
    ports:
      - "16686:16686"   # Jaeger UI
      - "4318:4318"     # OTLP HTTP
    networks:
      - ghcp_network
```

Then set in `.env`:

```
OTEL_EXPORTER_ENDPOINT=http://host.docker.internal:4318
```

After creating a session and sending prompts:

1. **Jaeger UI** ([http://localhost:16686](http://localhost:16686)) — browse distributed traces across SDK → CLI → tools
2. **Audit API** (`GET /telemetry/sessions/{id}/audit`) — structured log of every prompt, tool call, and file change
3. **Metrics API** (`GET /telemetry/sessions/{id}/metrics`) — live counters for the session
4. **Frontend panel** — real-time streaming events in the browser

---

## Production Considerations

| Concern | Recommendation |
|---|---|
| **Trace storage** | Export to Azure Monitor via Application Insights OTLP endpoint |
| **Audit log persistence** | Forward audit entries to a durable store (database, blob storage) in the `onSessionEnd` hook |
| **Log aggregation** | Use Azure Container Apps built-in log streaming to Azure Monitor / Log Analytics |
| **Alerting** | Set up Azure Monitor alerts on error events from the `onErrorOccurred` hook |
| **Compliance** | The audit log captures every prompt and tool invocation — archive for compliance requirements |
| **Cost** | `captureContent: true` increases trace size; disable in high-volume production if content capture isn't needed |

---

## Environment Variables Reference

| Variable | Where | Default | Description |
|---|---|---|---|
| `LOG_LEVEL` | Studio `.env` | `INFO` | Studio app log verbosity |
| `OTEL_EXPORTER_ENDPOINT` | Container env | *(empty)* | OTLP collector endpoint |
| `OTEL_TRACE_FILE` | Container env | `/workspace/.copilot-traces.jsonl` | File trace output path |
| `APPLICATIONINSIGHTS_CONNECTION_STRING` | Studio `.env` | *(empty)* | Azure Monitor connection (production) |
