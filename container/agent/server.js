/**
 * Session Agent – Express API server that runs inside each container session.
 *
 * Responsibilities:
 *  - Accept prompts from the Studio and invoke the Copilot SDK bridge
 *  - Manage worker app lifecycle (create, start, stop, export, delete)
 *  - Expose a WebSocket for streaming build/SDK output
 *  - Provide health and telemetry endpoints
 */

import express from "express";
import http from "http";
import { WebSocketServer } from "ws";

import { CopilotBridge } from "./copilot_bridge.js";
import { AppManager } from "./app_manager.js";
import { Telemetry } from "./telemetry.js";

const PORT = process.env.AGENT_PORT || 8080;
const SESSION_ID = process.env.SESSION_ID || "local";
const USER_ID = process.env.USER_ID || "dev";

const app = express();
app.use(express.json());

const server = http.createServer(app);
const wss = new WebSocketServer({ server, path: "/agent/stream" });

const telemetry = new Telemetry(SESSION_ID);
const appManager = new AppManager(telemetry);
const copilotBridge = new CopilotBridge(appManager, telemetry);

// ── Health ──────────────────────────────────────────────────────────────────

app.get("/health", (_req, res) => {
  res.json({ status: "ok", session_id: SESSION_ID });
});

// ── Agent / Prompt ──────────────────────────────────────────────────────────

// Probe network egress to GitHub API. ACA may block or restrict outbound.
async function probeGitHubEgress(token) {
  const probes = [
    "https://api.github.com/user",
    "https://api.githubcopilot.com/models",
    "https://api.individual.githubcopilot.com/models",
  ];
  const results = {};
  for (const url of probes) {
    try {
      const ctrl = new AbortController();
      const timer = setTimeout(() => ctrl.abort(), 5000);
      const r = await fetch(url, {
        headers: token ? { Authorization: `Bearer ${token}`, "User-Agent": "GitHubCopilotChat/0.26.0" } : {},
        signal: ctrl.signal,
      });
      clearTimeout(timer);
      results[url] = { status: r.status, ok: r.ok };
    } catch (e) {
      results[url] = { error: e.message, name: e.name };
    }
  }
  return results;
}

app.post("/agent/prompt", async (req, res) => {
  const { prompt, app_name, github_token } = req.body;
  if (!prompt) {
    return res.status(400).json({ error: "prompt is required" });
  }

  // First-call diagnostic: probe egress so we can see in telemetry what's reachable.
  if (!global.__egress_probed && github_token) {
    global.__egress_probed = true;
    try {
      const probe = await probeGitHubEgress(github_token);
      telemetry.log("egress_probe", probe);
    } catch (e) {
      telemetry.log("egress_probe_error", { error: e.message });
    }
  }

  telemetry.log("prompt_received", { prompt, app_name, has_token: !!github_token, token_len: github_token ? github_token.length : 0, token_prefix: github_token ? github_token.substring(0, 4) : null });

  try {
    const result = await copilotBridge.handlePrompt(prompt, app_name, null, github_token);
    res.json(result);
  } catch (err) {
    telemetry.log("prompt_error", { error: err.message });
    res.status(500).json({ error: err.message });
  }
});

// ── Worker App Management ───────────────────────────────────────────────────

app.post("/apps/create", async (req, res) => {
  const { name } = req.body;
  if (!name) {
    return res.status(400).json({ error: "name is required" });
  }
  try {
    const info = await appManager.createApp(name);
    res.status(201).json(info);
  } catch (err) {
    res.status(500).json({ error: err.message });
  }
});

app.get("/apps", (_req, res) => {
  res.json({ apps: appManager.listApps() });
});

app.post("/apps/:name/start", async (req, res) => {
  try {
    const info = await appManager.startApp(req.params.name);
    res.json(info);
  } catch (err) {
    res.status(500).json({ error: err.message });
  }
});

app.post("/apps/:name/stop", async (req, res) => {
  try {
    await appManager.stopApp(req.params.name);
    res.json({ status: "stopped" });
  } catch (err) {
    res.status(500).json({ error: err.message });
  }
});

app.post("/apps/:name/export", async (req, res) => {
  try {
    const archive = await appManager.exportApp(req.params.name);
    res.set("Content-Type", "application/zip");
    res.set(
      "Content-Disposition",
      `attachment; filename="${req.params.name}.zip"`
    );
    archive.pipe(res);
    archive.finalize();
  } catch (err) {
    res.status(500).json({ error: err.message });
  }
});

app.delete("/apps/:name", async (req, res) => {
  try {
    await copilotBridge.destroySession(req.params.name);
    await appManager.deleteApp(req.params.name);
    res.status(204).end();
  } catch (err) {
    res.status(500).json({ error: err.message });
  }
});

// ── File browsing ───────────────────────────────────────────────────────────

app.get("/apps/:name/files", async (req, res) => {
  try {
    const files = await appManager.listFiles(req.params.name);
    res.json({ files });
  } catch (err) {
    res.status(500).json({ error: err.message });
  }
});

app.get("/apps/:name/files/*", async (req, res) => {
  try {
    const filePath = req.params[0];
    const content = await appManager.readFile(req.params.name, filePath);
    res.json({ path: filePath, content });
  } catch (err) {
    res.status(err.code === "ENOENT" ? 404 : 500).json({ error: err.message });
  }
});

// ── Preview proxy ───────────────────────────────────────────────────────────
// Forward /preview/<appName>/<...> to the worker app's local Vite dev server
// running on localhost:<app.port>. Required for ACA where only the agent's
// targetPort (8080) is exposed externally.
function proxyToApp(req, res, appName, restPath) {
  const apps = appManager.listApps();
  const app = apps.find((a) => a.name === appName);
  if (!app || !app.port) {
    res.statusCode = 404;
    res.setHeader("Content-Type", "text/plain");
    res.end(`App "${appName}" not found or not running`);
    return;
  }
  const targetPath = restPath.startsWith("/") ? restPath : `/${restPath}`;
  const headers = { ...req.headers };
  delete headers["host"];
  delete headers["connection"];
  // Strip the X-Forwarded-* headers added by ACA so vite's dev origin checks pass
  headers["host"] = `localhost:${app.port}`;
  const options = {
    hostname: "127.0.0.1",
    port: app.port,
    path: targetPath + (req.url.includes("?") ? req.url.substring(req.url.indexOf("?")) : ""),
    method: req.method,
    headers,
  };
  const proxyReq = http.request(options, (proxyRes) => {
    res.writeHead(proxyRes.statusCode, proxyRes.headers);
    proxyRes.pipe(res);
  });
  proxyReq.on("error", (err) => {
    telemetry.log("preview_proxy_error", { app: appName, error: err.message });
    if (!res.headersSent) {
      res.statusCode = 502;
      res.setHeader("Content-Type", "text/plain");
      res.end(`Preview proxy error: ${err.message}`);
    }
  });
  req.pipe(proxyReq);
}

// Express route — capture /preview/<appName>/<rest>
app.all(/^\/preview\/([^/]+)(\/.*)?$/, (req, res) => {
  const appName = req.params[0];
  const rest = req.params[1] || "/";
  proxyToApp(req, res, appName, rest);
});

// ── Telemetry & Observability ────────────────────────────────────────────────

app.get("/telemetry", (_req, res) => {
  res.json(telemetry.getEntries());
});

app.get("/telemetry/audit", (_req, res) => {
  res.json({ audit: copilotBridge.getAuditLog() });
});

app.get("/telemetry/metrics", (_req, res) => {
  res.json({ metrics: copilotBridge.getMetrics() });
});

// ── WebSocket streaming ─────────────────────────────────────────────────────

wss.on("connection", (ws) => {
  telemetry.log("ws_connected");

  // Forward telemetry events to connected clients
  const handler = (entry) => {
    if (ws.readyState === ws.OPEN) {
      ws.send(JSON.stringify(entry));
    }
  };
  telemetry.on("entry", handler);

  ws.on("message", async (data) => {
    try {
      const msg = JSON.parse(data.toString());
      if (msg.type === "prompt") {
        // Stream Copilot SDK events directly to the WebSocket client
        const onEvent = (event) => {
          if (ws.readyState === ws.OPEN) {
            ws.send(JSON.stringify(event));
          }
        };
        const result = await copilotBridge.handlePrompt(
          msg.prompt,
          msg.app_name,
          onEvent
        );
        ws.send(JSON.stringify({ event: "done", data: result }));
      }
    } catch (err) {
      ws.send(JSON.stringify({ event: "error", data: err.message }));
    }
  });

  ws.on("close", () => {
    telemetry.off("entry", handler);
    telemetry.log("ws_disconnected");
  });
});

// ── Start ───────────────────────────────────────────────────────────────────

server.listen(PORT, () => {
  telemetry.log("agent_started", { port: PORT, session_id: SESSION_ID });
  console.log(`Session agent listening on :${PORT}  (session=${SESSION_ID})`);
});

// Graceful shutdown – clean up Copilot SDK client
const shutdown = async () => {
  telemetry.log("agent_shutting_down");
  await copilotBridge.shutdown();
  server.close();
  process.exit(0);
};
process.on("SIGTERM", shutdown);
process.on("SIGINT", shutdown);
