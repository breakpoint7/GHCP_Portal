/**
 * Copilot Studio – frontend logic.
 *
 * Communicates with the FastAPI backend to manage sessions, send prompts,
 * preview worker apps, and display telemetry.
 */

(() => {
  "use strict";

  // ── Config ────────────────────────────────────────────────────────────────
  const API = "";  // Same origin; empty base path

  // Restore auth from localStorage if available
  const savedAuth = JSON.parse(localStorage.getItem("ghcp_auth") || "null");
  let USER_ID = savedAuth?.user_id || "dev-user";
  let USER_NAME = savedAuth?.name || "Developer";
  let HEADERS = {
    "Content-Type": "application/json",
    "X-User-Id": USER_ID,
    "X-User-Name": USER_NAME,
  };

  function updateHeaders() {
    HEADERS = {
      "Content-Type": "application/json",
      "X-User-Id": USER_ID,
      "X-User-Name": USER_NAME,
    };
  }

  function saveAuth(userId, name, login, avatarUrl) {
    localStorage.setItem("ghcp_auth", JSON.stringify({
      user_id: userId, name, login, avatar_url: avatarUrl,
    }));
  }

  function clearAuth() {
    localStorage.removeItem("ghcp_auth");
  }

  // ── State ─────────────────────────────────────────────────────────────────
  let currentSessionId = null;
  let currentAppName = null;
  let ws = null;

  // ── DOM refs ──────────────────────────────────────────────────────────────
  const sessionSelect = document.getElementById("session-select");
  const btnNewSession = document.getElementById("btn-new-session");
  const btnDestroySession = document.getElementById("btn-destroy-session");
  const appsUl = document.getElementById("apps-ul");
  const chatMessages = document.getElementById("chat-messages");
  const chatForm = document.getElementById("chat-form");
  const chatInput = document.getElementById("chat-input");
  const previewFrame = document.getElementById("preview-frame");
  const previewLabel = document.getElementById("preview-label");
  const btnExport = document.getElementById("btn-export");
  const btnDeleteApp = document.getElementById("btn-delete-app");
  const btnRefresh = document.getElementById("btn-refresh");
  const telemetryLog = document.getElementById("telemetry-log");
  const btnGitHubLogin = document.getElementById("btn-github-login");
  const githubUserEl = document.getElementById("github-user");
  const githubAvatar = document.getElementById("github-avatar");
  const githubLoginName = document.getElementById("github-login-name");
  const btnGitHubLogout = document.getElementById("btn-github-logout");
  const btnToggleCode = document.getElementById("btn-toggle-code");
  const codePanel = document.getElementById("code-panel");
  const fileTree = document.getElementById("file-tree");
  const codeText = document.getElementById("code-text");

  // ── Helpers ───────────────────────────────────────────────────────────────

  async function api(method, path, body) {
    const opts = { method, headers: HEADERS };
    if (body) opts.body = JSON.stringify(body);
    const resp = await fetch(`${API}${path}`, opts);
    if (!resp.ok) {
      const err = await resp.text();
      throw new Error(`${resp.status}: ${err}`);
    }
    if (resp.status === 204) return null;
    const ct = resp.headers.get("content-type") || "";
    if (ct.includes("json")) return resp.json();
    return resp;
  }

  function addMessage(text, cls = "system") {
    const div = document.createElement("div");
    div.className = `msg ${cls}`;
    div.textContent = text;
    chatMessages.appendChild(div);
    chatMessages.scrollTop = chatMessages.scrollHeight;
  }

  // Tracks entries already shown so the polling fallback doesn't dupe the WS.
  const _seenTelemetry = new Set();
  function _telemetryKey(entry) {
    if (entry && entry.timestamp && entry.event) {
      return `${entry.timestamp}|${entry.event}`;
    }
    return null;
  }

  function logTelemetry(entry) {
    const key = _telemetryKey(entry);
    if (key) {
      if (_seenTelemetry.has(key)) return;
      _seenTelemetry.add(key);
    }
    telemetryLog.textContent += JSON.stringify(entry, null, 2) + "\n";
    telemetryLog.scrollTop = telemetryLog.scrollHeight;
  }

  function clearTelemetry() {
    _seenTelemetry.clear();
    telemetryLog.textContent = "";
  }

  /** Force-reload the preview iframe (cache-bust). */
  function reloadPreview() {
    if (previewFrame.src && previewFrame.src !== "about:blank") {
      const url = new URL(previewFrame.src);
      url.searchParams.set("_t", Date.now());
      previewFrame.src = url.toString();
    }
  }

  /** Set the preview iframe to the given URL. */
  function setPreview(url, label) {
    if (url) {
      previewFrame.src = url;
      previewLabel.textContent = label || "Preview";
    }
  }

  btnRefresh.addEventListener("click", () => reloadPreview());

  // ── Code View ─────────────────────────────────────────────────────────────

  let codeViewOpen = false;

  btnToggleCode.addEventListener("click", () => {
    codeViewOpen = !codeViewOpen;
    if (codeViewOpen) {
      previewFrame.style.display = "none";
      codePanel.style.display = "flex";
      btnToggleCode.classList.add("active");
      btnToggleCode.textContent = "Preview";
      loadFileTree();
    } else {
      codePanel.style.display = "none";
      previewFrame.style.display = "";
      btnToggleCode.classList.remove("active");
      btnToggleCode.textContent = "Code";
    }
  });

  async function loadFileTree() {
    if (!currentSessionId || !currentAppName) {
      fileTree.innerHTML = "<li>No app selected</li>";
      return;
    }
    try {
      const data = await api(
        "GET",
        `/sessions/${currentSessionId}/apps/${currentAppName}/files`
      );
      fileTree.innerHTML = "";
      for (const f of data.files) {
        const li = document.createElement("li");
        const indent = (f.path.split("/").length - 1) * 12;
        li.style.paddingLeft = `${indent + 8}px`;

        if (f.type === "dir") {
          li.textContent = `📁 ${f.path.split("/").pop()}`;
          li.classList.add("dir");
        } else {
          li.textContent = `📄 ${f.path.split("/").pop()}`;
          li.addEventListener("click", () => loadFile(f.path, li));
        }
        fileTree.appendChild(li);
      }
    } catch (e) {
      fileTree.innerHTML = `<li>Error: ${e.message}</li>`;
    }
  }

  async function loadFile(filePath, li) {
    // Highlight active file
    fileTree.querySelectorAll("li.active").forEach((el) => el.classList.remove("active"));
    if (li) li.classList.add("active");

    try {
      const data = await api(
        "GET",
        `/sessions/${currentSessionId}/apps/${currentAppName}/files/${filePath}`
      );
      codeText.textContent = data.content;
    } catch (e) {
      codeText.textContent = `Error loading file: ${e.message}`;
    }
  }

  // ── GitHub Login ───────────────────────────────────────────────────────────

  function showLoggedIn(login, name, avatarUrl) {
    btnGitHubLogin.style.display = "none";
    githubUserEl.style.display = "inline";
    githubLoginName.textContent = name || login;
    if (avatarUrl) githubAvatar.src = avatarUrl;
    btnNewSession.disabled = false;
  }

  function showLoggedOut() {
    btnGitHubLogin.style.display = "inline";
    githubUserEl.style.display = "none";
    btnNewSession.disabled = true;
  }

  btnGitHubLogin.addEventListener("click", async () => {
    try {
      btnGitHubLogin.disabled = true;
      btnGitHubLogin.textContent = "Starting…";

      const flow = await api("POST", "/auth/github/device");

      // Show the user code and verification URL
      addMessage(
        `To login, go to ${flow.verification_uri} and enter code: ${flow.user_code}`,
      );

      // Open GitHub device verification in a new tab
      window.open(flow.verification_uri, "_blank");

      // Poll for completion
      const interval = (flow.interval || 5) * 1000;
      btnGitHubLogin.textContent = `Code: ${flow.user_code}`;

      const poll = async () => {
        try {
          const result = await api("POST", "/auth/github/poll", {
            device_code: flow.device_code,
          });

          if (result.error === "authorization_pending") {
            setTimeout(poll, interval);
            return;
          }
          if (result.error === "slow_down") {
            setTimeout(poll, interval + 5000);
            return;
          }
          if (result.error) {
            addMessage(`GitHub login failed: ${result.error}`);
            btnGitHubLogin.textContent = "Login with GitHub";
            btnGitHubLogin.disabled = false;
            return;
          }

          // Success!
          USER_ID = result.user_id;
          USER_NAME = result.name || result.login;
          updateHeaders();
          saveAuth(USER_ID, USER_NAME, result.login, result.avatar_url);
          showLoggedIn(result.login, result.name, result.avatar_url);
          addMessage(`Logged in as ${result.login}`);
          await refreshSessions();
        } catch (e) {
          addMessage(`Login error: ${e.message}`);
          btnGitHubLogin.textContent = "Login with GitHub";
          btnGitHubLogin.disabled = false;
        }
      };

      setTimeout(poll, interval);
    } catch (e) {
      addMessage(`Login error: ${e.message}`);
      btnGitHubLogin.textContent = "Login with GitHub";
      btnGitHubLogin.disabled = false;
    }
  });

  btnGitHubLogout.addEventListener("click", async () => {
    try {
      await api("POST", "/auth/github/logout");
    } catch { /* ignore */ }
    USER_ID = "dev-user";
    USER_NAME = "Developer";
    updateHeaders();
    clearAuth();
    showLoggedOut();
    addMessage("Logged out of GitHub.");
  });

  // ── Sessions ──────────────────────────────────────────────────────────────

  async function refreshSessions() {
    const data = await api("GET", "/sessions");
    sessionSelect.innerHTML = '<option value="">— select session —</option>';
    for (const s of data.sessions) {
      const opt = document.createElement("option");
      opt.value = s.session_id;
      opt.textContent = `${s.session_id} (${s.status})`;
      sessionSelect.appendChild(opt);
    }
    if (currentSessionId) sessionSelect.value = currentSessionId;
  }

  btnNewSession.addEventListener("click", async () => {
    // Reset state BEFORE creating the session
    currentAppName = null;
    previewFrame.src = "about:blank";
    previewLabel.textContent = "No preview";
    appsUl.innerHTML = "";
    btnExport.disabled = true;
    btnDeleteApp.disabled = true;
    disconnectWebSocket();
    clearTelemetry();

    try {
      addMessage("Creating new session…");
      const s = await api("POST", "/sessions");
      currentSessionId = s.session_id;
      addMessage(`Session ${s.session_id} ready.`);
      await refreshSessions();
      connectWebSocket();
      await refreshApps();
    } catch (e) {
      if (e.message.includes("No GitHub token") || e.message.includes("login")) {
        addMessage("Session expired — please login with GitHub again.");
        clearAuth();
        showLoggedOut();
      } else {
        addMessage(`Error: ${e.message}`);
      }
    }
  });

  btnDestroySession.addEventListener("click", async () => {
    if (!currentSessionId) return;
    try {
      await api("DELETE", `/sessions/${currentSessionId}`);
      addMessage(`Session ${currentSessionId} destroyed.`);
      currentSessionId = null;
      currentAppName = null;
      previewFrame.src = "about:blank";
      previewLabel.textContent = "No preview";
      appsUl.innerHTML = "";
      disconnectWebSocket();
      await refreshSessions();
    } catch (e) {
      addMessage(`Error: ${e.message}`);
    }
  });

  sessionSelect.addEventListener("change", async () => {
    currentSessionId = sessionSelect.value || null;
    currentAppName = null;
    previewFrame.src = "about:blank";
    previewLabel.textContent = "No preview";
    appsUl.innerHTML = "";
    btnExport.disabled = true;
    btnDeleteApp.disabled = true;
    disconnectWebSocket();
    clearTelemetry();
    if (currentSessionId) {
      connectWebSocket();
      await refreshApps();
    }
  });

  // ── Apps ───────────────────────────────────────────────────────────────────

  async function refreshApps() {
    if (!currentSessionId) return;
    try {
      const data = await api("GET", `/sessions/${currentSessionId}/apps`);
      appsUl.innerHTML = "";
      for (const app of data.apps) {
        const li = document.createElement("li");
        li.textContent = `${app.name} [${app.status}]`;
        li.dataset.name = app.name;
        if (app.name === currentAppName) li.classList.add("active");
        li.addEventListener("click", () => selectApp(app));
        appsUl.appendChild(li);
      }
      btnExport.disabled = !currentAppName;
      btnDeleteApp.disabled = !currentAppName;
    } catch {
      // session may not be ready yet
    }
  }

  async function selectApp(app) {
    currentAppName = app.name;
    // Always call start_preview to get the correct Docker-mapped URL
    try {
      const info = await api(
        "POST",
        `/sessions/${currentSessionId}/apps/${app.name}/preview`
      );
      if (info.preview_url) {
        setPreview(info.preview_url, `Preview: ${app.name}`);
      }
    } catch {
      // If preview fails, try using whatever URL we have
      if (app.preview_url) {
        setPreview(app.preview_url, `Preview: ${app.name}`);
      }
    }
    btnExport.disabled = false;
    btnDeleteApp.disabled = false;
    await refreshApps();
  }

  btnExport.addEventListener("click", async () => {
    if (!currentSessionId || !currentAppName) return;
    try {
      const resp = await api(
        "POST",
        `/sessions/${currentSessionId}/apps/${currentAppName}/export`
      );
      // Trigger download
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${currentAppName}.zip`;
      a.click();
      URL.revokeObjectURL(url);
      addMessage(`Exported ${currentAppName}.zip`);
    } catch (e) {
      addMessage(`Export error: ${e.message}`);
    }
  });

  btnDeleteApp.addEventListener("click", async () => {
    if (!currentSessionId || !currentAppName) return;
    try {
      await api(
        "DELETE",
        `/sessions/${currentSessionId}/apps/${currentAppName}`
      );
      addMessage(`Deleted app ${currentAppName}.`);
      currentAppName = null;
      previewFrame.src = "about:blank";
      previewLabel.textContent = "No preview";
      await refreshApps();
    } catch (e) {
      addMessage(`Delete error: ${e.message}`);
    }
  });

  // ── Chat / Prompt ─────────────────────────────────────────────────────────

  chatForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = chatInput.value.trim();
    if (!text || !currentSessionId) return;

    addMessage(text, "user");
    chatInput.value = "";

    try {
      const data = await api("POST", `/sessions/${currentSessionId}/prompt`, {
        prompt: text,
        app_name: currentAppName,
      });
      addMessage(data.message);
      if (data.app_name) {
        currentAppName = data.app_name;
      }
      if (data.preview_url) {
        setPreview(data.preview_url, `Preview: ${currentAppName}`);
      } else if (currentAppName) {
        // No new URL but app exists – reload in case files changed (HMR may not catch everything)
        setTimeout(reloadPreview, 1500);
      }
      await refreshApps();
    } catch (e) {
      addMessage(`Error: ${e.message}`);
    }
  });

  // ── WebSocket ─────────────────────────────────────────────────────────────

  // ACA Dynamic Sessions doesn't proxy WebSocket upgrades, so the
  // /agent/stream WS closes immediately. When that happens, fall back to
  // polling the REST telemetry endpoint. logTelemetry's dedupe merges the
  // two sources cleanly when both deliver the same entry.
  let telemetryPollTimer = null;

  async function pollTelemetryOnce() {
    if (!currentSessionId) return;
    try {
      const data = await api("GET", `/telemetry/sessions/${currentSessionId}`);
      const entries = (data && data.entries) || [];
      for (const e of entries) logTelemetry(e);
    } catch (err) {
      logTelemetry({ event: "_poll_error", data: { error: String(err) } });
    }
  }

  function startTelemetryPolling(intervalMs = 1500) {
    stopTelemetryPolling();
    logTelemetry({ event: "_poll_started", data: { intervalMs } });
    pollTelemetryOnce();
    telemetryPollTimer = setInterval(pollTelemetryOnce, intervalMs);
  }

  function stopTelemetryPolling() {
    if (telemetryPollTimer) {
      clearInterval(telemetryPollTimer);
      telemetryPollTimer = null;
    }
  }

  function connectWebSocket() {
    disconnectWebSocket();
    if (!currentSessionId) return;

    const proto = location.protocol === "https:" ? "wss" : "ws";
    const url = `${proto}://${location.host}/sessions/${currentSessionId}/stream?user_id=${USER_ID}`;

    ws = new WebSocket(url);
    ws.onmessage = (e) => {
      try {
        const msg = JSON.parse(e.data);
        logTelemetry(msg);
        if (msg.event === "done" && msg.data) {
          addMessage(msg.data.message || JSON.stringify(msg.data));
        }
      } catch {
        logTelemetry({ raw: e.data });
      }
    };
    ws.onclose = () => {
      logTelemetry({ event: "ws_closed" });
    };
    ws.onerror = () => {
      // onclose will follow.
    };

    // Always poll the REST telemetry endpoint as a backstop. The WS path is
    // unreliable under ACA Dynamic Sessions (the upgrade to the agent fails
    // through the proxy even when the browser-to-Studio WS accepts), and
    // even under Docker the dedupe in logTelemetry makes overlap harmless.
    startTelemetryPolling();
  }

  function disconnectWebSocket() {
    stopTelemetryPolling();
    if (ws) {
      ws.close();
      ws = null;
    }
  }

  // ── Init ──────────────────────────────────────────────────────────────────
  // Start with new-session disabled until GitHub login
  btnNewSession.disabled = true;

  // Show provider badge
  const providerBadge = document.getElementById("provider-badge");
  let currentProvider = "docker";

  function updateProviderBadge(prov) {
    currentProvider = prov;
    providerBadge.textContent = prov === "aca" ? "ACA" : "Docker";
    providerBadge.style.background = prov === "aca" ? "#0078d4" : "#2496ed";
    providerBadge.style.color = "#fff";
  }

  providerBadge.addEventListener("click", async () => {
    const newProvider = currentProvider === "docker" ? "aca" : "docker";
    if (!confirm(`Switch to ${newProvider.toUpperCase()}? Active sessions will not be migrated.`)) return;
    try {
      const resp = await fetch("/provider", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ provider: newProvider }),
      });
      const data = await resp.json();
      if (data.provider) {
        updateProviderBadge(data.provider);
        addMessage(`Switched to ${data.provider.toUpperCase()} provider.`);
        // Clear current session state since provider changed
        currentSessionId = null;
        currentAppName = null;
        previewFrame.src = "about:blank";
        previewLabel.textContent = "No preview";
        appsUl.innerHTML = "";
        disconnectWebSocket();
        await refreshSessions();
      }
    } catch (e) {
      addMessage(`Switch failed: ${e.message}`);
    }
  });

  (async () => {
    try {
      const h = await fetch("/health");
      const info = await h.json();
      updateProviderBadge(info.provider || "docker");
    } catch {
      providerBadge.textContent = "?";
    }
  })();

  (async () => {
    // If we have saved auth, restore the UI immediately
    if (savedAuth) {
      USER_ID = savedAuth.user_id;
      USER_NAME = savedAuth.name || savedAuth.login;
      updateHeaders();
      showLoggedIn(savedAuth.login, savedAuth.name, savedAuth.avatar_url);
    }

    // Verify with the backend that the token is still valid
    try {
      const status = await api("GET", "/auth/github/status");
      if (status.authenticated) {
        USER_ID = status.user_id || USER_ID;
        USER_NAME = status.name || status.login || USER_NAME;
        updateHeaders();
        saveAuth(USER_ID, USER_NAME, status.login, status.avatar_url);
        showLoggedIn(status.login, status.name, status.avatar_url);
      } else if (!savedAuth) {
        showLoggedOut();
      }
      // If savedAuth exists but backend lost the token, keep the UI
      // logged in — they'll re-auth when they try to create a session
    } catch {
      if (!savedAuth) showLoggedOut();
    }
    await refreshSessions();
  })();
})();
