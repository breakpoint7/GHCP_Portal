/**
 * Copilot Bridge – integrates the official GitHub Copilot CLI SDK.
 *
 * Uses @github/copilot-sdk CopilotClient to create agentic sessions
 * that can autonomously read/write files, run shell commands, and
 * build React applications inside the container.
 *
 * The SDK bundles the Copilot CLI automatically and communicates
 * with it via JSON-RPC.  Authentication is via GITHUB_TOKEN env var.
 */

import path from "path";
import fs from "fs/promises";
import { CopilotClient, approveAll } from "@github/copilot-sdk";

const WORKSPACE = process.env.WORKSPACE_DIR || "/workspace";
const GITHUB_TOKEN = process.env.GITHUB_TOKEN || "";
const OTEL_ENDPOINT = process.env.OTEL_EXPORTER_ENDPOINT || "";
const OTEL_TRACE_FILE = process.env.OTEL_TRACE_FILE || "/workspace/.copilot-traces.jsonl";

const SYSTEM_MESSAGE_CONTENT = `You are a React application builder running inside an isolated container.

CRITICAL RULES:
- Every app directory is ALREADY scaffolded. The files EXIST. Do NOT check if they exist. Do NOT ask the user to confirm.
- Always use ABSOLUTE paths (e.g., /workspace/my-app/src/App.jsx). Never use relative paths.
- Start by directly editing the files. The main file to edit is src/App.jsx at the ABSOLUTE path shown in the prompt.
- Do NOT run "npm create vite", "npx create-react-app", or any scaffolding command.
- Do NOT run "ls", "find", or directory listing commands to verify the scaffold.
- Use React 18 functional components with hooks.
- If you need additional npm packages, run "npm install <package>" in the app directory.
- After making changes, provide a brief summary.

The scaffold contains: package.json, vite.config.js, index.html, src/main.jsx, src/App.jsx, and node_modules/.
`;

class CopilotBridge {
  /**
   * @param {import('./app_manager.js').AppManager} appManager
   * @param {import('./telemetry.js').Telemetry} telemetry
   */
  constructor(appManager, telemetry) {
    this.appManager = appManager;
    this.telemetry = telemetry;

    /** @type {CopilotClient | null} */
    this.client = null;
    /** @type {string} */
    this.activeToken = GITHUB_TOKEN || "";
    /** @type {Map<string, import('@github/copilot-sdk').CopilotSession>} */
    this.sessions = new Map(); // appName → CopilotSession
    /** @type {Array<object>} */
    this.auditLog = []; // structured audit trail
    /** @type {Map<string, {start: number, toolCalls: number, prompts: number, files: string[]}>} */
    this.sessionMetrics = new Map();
  }

  /** Lazily create and start the CopilotClient with OTel telemetry.
   *  If a new token is provided and differs from the active one,
   *  the existing client is stopped and a new one is created.
   */
  async _ensureClient(token) {
    const effectiveToken = token || this.activeToken || GITHUB_TOKEN;

    if (!effectiveToken) {
      throw new Error("No GitHub token available. Pass github_token in the request body.");
    }

    // If token changed, tear down the old client and sessions
    if (this.client && effectiveToken !== this.activeToken) {
      this.telemetry.log("copilot_client_token_changed");
      await this.shutdown();
    }

    if (this.client) return this.client;

    this.activeToken = effectiveToken;
    this.telemetry.log("copilot_client_starting");

    // Set the token as env vars so the bundled CLI subprocess can also find it
    process.env.GITHUB_TOKEN = effectiveToken;
    process.env.GH_TOKEN = effectiveToken;
    process.env.COPILOT_GITHUB_TOKEN = effectiveToken;

    // Build telemetry config — prefer OTLP endpoint, fall back to file export
    const telemetryConfig = {};
    if (OTEL_ENDPOINT) {
      telemetryConfig.otlpEndpoint = OTEL_ENDPOINT;
      telemetryConfig.sourceName = "copilot-studio-session";
      telemetryConfig.captureContent = true;
    } else {
      telemetryConfig.filePath = OTEL_TRACE_FILE;
      telemetryConfig.exporterType = "file";
      telemetryConfig.sourceName = "copilot-studio-session";
      telemetryConfig.captureContent = true;
    }

    this.client = new CopilotClient({
      gitHubToken: this.activeToken,
      useLoggedInUser: false,
      logLevel: "info",
      telemetry: telemetryConfig,
    });

    await this.client.start();
    this.telemetry.log("copilot_client_started", {
      otel: OTEL_ENDPOINT ? "otlp" : "file",
    });
    return this.client;
  }

  /** Record an audit log entry. */
  _audit(entry) {
    const full = { ...entry, timestamp: Date.now() };
    this.auditLog.push(full);
    this.telemetry.log("audit", entry);
  }

  /** Get or create a Copilot session with hooks and streaming events. */
  async _ensureSession(appName, token) {
    if (this.sessions.has(appName)) {
      return this.sessions.get(appName);
    }

    const client = await this._ensureClient(token);
    const appDir = path.join(WORKSPACE, appName);

    const session = await client.createSession({
      model: "gpt-4.1",
      streaming: true,
      onPermissionRequest: approveAll,
      systemMessage: {
        content: SYSTEM_MESSAGE_CONTENT + `\nCurrent app directory: ${appDir}`,
      },

      // ── Hooks for auditing, metrics, and observability ────────────
      hooks: {
        onSessionStart: async (input, invocation) => {
          this.sessionMetrics.set(invocation.sessionId, {
            start: input.timestamp,
            toolCalls: 0,
            prompts: 0,
            files: [],
          });
          this._audit({
            event: "session_start",
            sessionId: invocation.sessionId,
            app_name: appName,
            cwd: input.cwd,
            source: input.source,
          });
          return {
            additionalContext: `App directory: ${appDir}. Always work within this directory.`,
          };
        },

        onUserPromptSubmitted: async (input, invocation) => {
          const m = this.sessionMetrics.get(invocation.sessionId);
          if (m) m.prompts++;
          this._audit({
            event: "user_prompt",
            sessionId: invocation.sessionId,
            app_name: appName,
            prompt: input.prompt,
          });
          return null;
        },

        onPreToolUse: async (input, invocation) => {
          const m = this.sessionMetrics.get(invocation.sessionId);
          if (m) m.toolCalls++;
          this._audit({
            event: "tool_call",
            sessionId: invocation.sessionId,
            app_name: appName,
            toolName: input.toolName,
            toolArgs: input.toolArgs,
          });
          // Track file modifications
          if (["write_file", "edit_file", "edit"].includes(input.toolName)) {
            const filePath = input.toolArgs?.path || input.toolArgs?.file_path;
            if (filePath && m) m.files.push(filePath);
          }
          return { permissionDecision: "allow" };
        },

        onPostToolUse: async (input, invocation) => {
          this._audit({
            event: "tool_result",
            sessionId: invocation.sessionId,
            app_name: appName,
            toolName: input.toolName,
            resultLength: typeof input.toolResult === "string"
              ? input.toolResult.length
              : JSON.stringify(input.toolResult || "").length,
          });
          return null;
        },

        onSessionEnd: async (input, invocation) => {
          const m = this.sessionMetrics.get(invocation.sessionId);
          const durationSec = m ? ((input.timestamp - m.start) / 1000).toFixed(1) : "?";
          this._audit({
            event: "session_end",
            sessionId: invocation.sessionId,
            app_name: appName,
            reason: input.reason,
            duration_sec: durationSec,
            prompts: m?.prompts,
            toolCalls: m?.toolCalls,
            filesModified: m?.files,
          });
          this.sessionMetrics.delete(invocation.sessionId);
          return null;
        },

        onErrorOccurred: async (input, invocation) => {
          this._audit({
            event: "error",
            sessionId: invocation.sessionId,
            app_name: appName,
            errorContext: input.errorContext,
            error: input.error,
            recoverable: input.recoverable,
          });
          // Retry transient model errors
          if (input.errorContext === "model_call" && input.recoverable) {
            return { errorHandling: "retry" };
          }
          return null;
        },
      },
    });

    // ── Subscribe to additional streaming events for observability ───
    session.on("assistant.reasoning_delta", (event) => {
      this.telemetry.log("copilot_reasoning", {
        app_name: appName,
        chunk: event.data.deltaContent,
      });
    });

    session.on("assistant.reasoning", (event) => {
      this._audit({
        event: "reasoning_complete",
        sessionId: session.sessionId,
        app_name: appName,
        contentLength: event.data.content?.length,
      });
    });

    this.sessions.set(appName, session);
    this.telemetry.log("copilot_session_created", {
      app_name: appName,
      session_id: session.sessionId,
    });

    return session;
  }

  /**
   * Handle a natural language prompt.
   *
   * Uses the Copilot CLI SDK's agentic capabilities — the agent can
   * autonomously read/write files, run shell commands (npm install, etc.),
   * and build the React app.
   *
   * @param {string} userPrompt  Natural language instruction
   * @param {string|null} appName  Target app (optional)
   * @param {((event: any) => void)|null} onEvent  Optional streaming callback
   * @param {string|null} githubToken  Per-request GitHub token (for multi-user support)
   * @returns {Promise<{message: string, app_name: string, preview_url: string|null}>}
   */
  async handlePrompt(userPrompt, appName = null, onEvent = null, githubToken = null) {
    this.telemetry.log("copilot_prompt_start", { prompt: userPrompt, app_name: appName });

    // If no app specified, create one from the prompt
    if (!appName) {
      appName = this._slugify(userPrompt);
      await this.appManager.createApp(appName);
    }

    const appDir = path.join(WORKSPACE, appName);
    const session = await this._ensureSession(appName, githubToken);

    // Build a file listing so the agent knows what already exists
    let fileContext = "";
    try {
      const files = await this.appManager.listFiles(appName);
      const filePaths = files.filter(f => f.type === "file").map(f => f.path);
      fileContext = `\n\nExisting files in ${appDir}:\n${filePaths.join("\n")}\n`;
    } catch {
      fileContext = "";
    }

    // Subscribe to streaming events
    let responseContent = "";
    const unsubDelta = session.on("assistant.message_delta", (event) => {
      responseContent += event.data.deltaContent;
      this.telemetry.log("copilot_delta", { app_name: appName, chunk: event.data.deltaContent });
      if (onEvent) onEvent({ event: "delta", data: event.data.deltaContent });
    });

    const unsubTool = session.on("tool.execution_start", (event) => {
      this.telemetry.log("copilot_tool_start", { app_name: appName, tool: event.data });
      if (onEvent) onEvent({ event: "tool_start", data: event.data });
    });

    const unsubToolDone = session.on("tool.execution_complete", (event) => {
      this.telemetry.log("copilot_tool_done", { app_name: appName, tool: event.data });
      if (onEvent) onEvent({ event: "tool_done", data: event.data });
    });

    // Build the prompt with absolute paths and file listing
    const fullPrompt = `The app directory is ${appDir}. The main component file is ${appDir}/src/App.jsx.
The project is fully scaffolded and ready. Do NOT verify — just start editing.${fileContext}
Task: ${userPrompt}

Start by editing ${appDir}/src/App.jsx to implement the requested application.`;

    try {
      this.telemetry.log("copilot_send", { app_name: appName });

      const response = await session.sendAndWait({ prompt: fullPrompt });
      const finalMessage = response?.data?.content || responseContent || "Done.";

      this.telemetry.log("copilot_prompt_done", {
        app_name: appName,
        response_length: finalMessage.length,
      });

      // Auto-start the app if it isn't running
      let previewUrl = null;
      try {
        const info = await this.appManager.startApp(appName);
        previewUrl = info.preview_url || null;
      } catch {
        // App may already be running – Vite HMR will pick up file changes
      }

      return {
        message: finalMessage,
        app_name: appName,
        preview_url: previewUrl,
      };
    } catch (err) {
      this.telemetry.log("copilot_sdk_error", { error: err.message });
      throw new Error(`Copilot SDK error: ${err.message}`);
    } finally {
      unsubDelta();
      unsubTool();
      unsubToolDone();
    }
  }

  /** Clean up a session when an app is deleted. */
  async destroySession(appName) {
    const session = this.sessions.get(appName);
    if (session) {
      await session.disconnect();
      this.sessions.delete(appName);
      this.telemetry.log("copilot_session_destroyed", { app_name: appName });
    }
  }

  /** Shut down the client and all sessions. */
  async shutdown() {
    if (this.client) {
      await this.client.stop();
      this.client = null;
      this.sessions.clear();
      this.sessionMetrics.clear();
      this.telemetry.log("copilot_client_stopped");
    }
  }

  /** Return the audit log (for the /telemetry/audit endpoint). */
  getAuditLog() {
    return this.auditLog;
  }

  /** Return current session metrics. */
  getMetrics() {
    const result = {};
    for (const [sid, m] of this.sessionMetrics) {
      result[sid] = {
        duration_sec: ((Date.now() - m.start) / 1000).toFixed(1),
        prompts: m.prompts,
        toolCalls: m.toolCalls,
        filesModified: m.files,
      };
    }
    return result;
  }

  /** Turn a prompt into a URL-safe app name. */
  _slugify(text) {
    return text
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-|-$/g, "")
      .substring(0, 40);
  }
}

export { CopilotBridge };
