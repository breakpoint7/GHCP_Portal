# ── Session container image ──────────────────────────────────────
# Pre-bakes Node.js, the session agent, and the React template
# so new sessions start quickly without downloading deps.

FROM node:22-slim

# The Copilot CLI SDK agent may use git and other common tools
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# ── Install agent dependencies ──────────────────────────────────
COPY agent/package.json agent/package-lock.json* ./agent/
RUN cd agent && npm install --omit=dev

# ── Copy agent source ──────────────────────────────────────────
COPY agent/ ./agent/

# ── Pre-bake the React+Vite template with node_modules ─────────
COPY template/ /template/
RUN cd /template && npm install

# ── Create workspace directory ─────────────────────────────────
RUN mkdir -p /workspace

# ── Environment defaults ───────────────────────────────────────
ENV AGENT_PORT=8080
ENV WORKSPACE_DIR=/workspace
ENV TEMPLATE_DIR=/template
ENV OTEL_EXPORTER_ENDPOINT=""
ENV OTEL_TRACE_FILE="/workspace/.copilot-traces.jsonl"

EXPOSE 8080
# Expose a range of ports for worker app dev servers
EXPOSE 3001-3010

CMD ["node", "agent/server.js"]
