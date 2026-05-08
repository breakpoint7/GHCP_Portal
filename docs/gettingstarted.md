# Getting Started

This guide walks you through setting up, building, and running Copilot Studio locally using VS Code and Docker Desktop.

## Prerequisites

| Tool | Version | Purpose |
|---|---|---|
| [Python](https://www.python.org/downloads/) | 3.11+ | Studio web app runtime |
| [Node.js](https://nodejs.org/) | 20 LTS | Used inside session containers |
| [Docker Desktop](https://www.docker.com/products/docker-desktop/) | Latest | Container runtime for session isolation |
| [VS Code](https://code.visualstudio.com/) | Latest | IDE |
| [VS Code Python extension](https://marketplace.visualstudio.com/items?itemName=ms-python.python) | Latest | Python language support |

Ensure Docker Desktop is **running** before you proceed.

---

## 1. Clone and Open the Project

```powershell
git clone <your-repo-url> GHCP_Portal
cd GHCP_Portal
code .
```

VS Code will open the workspace. If prompted, install the recommended extensions.

---

## 2. Create a Python Virtual Environment

Open a terminal in VS Code (**Ctrl+`**) and run:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1          # Windows PowerShell
# source .venv/bin/activate         # macOS / Linux
```

> **VS Code tip:** After creating the venv, press **Ctrl+Shift+P** → *Python: Select Interpreter* and choose the `.venv` interpreter so linting and IntelliSense work correctly.

---

## 3. Install Python Dependencies

```powershell
pip install -r requirements.txt
```

This installs FastAPI, Uvicorn, the Docker SDK, testing packages, and all other dependencies.

---

## 4. Create a GitHub OAuth App

The Studio authenticates each user with GitHub via the device-code flow so the Copilot SDK inside the container can run on that user's behalf.

1. Go to [github.com/settings/applications/new](https://github.com/settings/applications/new)
2. Fill in:
   - **Application name**: `Copilot Studio` (or anything you like)
   - **Homepage URL**: `http://localhost:8000`
   - **Authorization callback URL**: `http://localhost:8000` (not actually used by device flow, but required)
   - **Enable Device Flow**: ✅ check the box
3. Click **Register application**
4. Copy the **Client ID** — you'll paste it into `.env` next

The user will also need a GitHub Copilot subscription (Individual or Business) on the account they sign in with.

---

## 5. Configure Environment Variables

Copy the example file and edit it:

```powershell
Copy-Item .env.example .env
```

At minimum set:

```
CONTAINER_PROVIDER=docker
GITHUB_OAUTH_CLIENT_ID=Ov23li...   # from step 4
```

The `ENTRA_*` and `ACA_*` blocks can stay empty for local Docker development.

---

## 6. Build the Session Container Image

The session agent runs inside Docker containers that the Studio spins up on demand. Build the image:

```powershell
docker build -t ghcp-session-agent:latest ./container
```

This pre-installs Node.js, the session agent, and the React + Vite template so new sessions start fast.

Verify the image exists:

```powershell
docker images ghcp-session-agent
```

> **Whenever you change anything under `container/`** (the agent or the React template), rebuild this image and destroy any existing sessions in the Studio so they pick up the new code.

---

## 7. Run the Studio App (Local — No Container)

The quickest way to iterate is to run the FastAPI app directly:

```powershell
uvicorn app.main:app --reload --reload-dir app --reload-dir frontend
```

The app starts at **http://localhost:8000**.

- Studio UI: [http://localhost:8000](http://localhost:8000)
- API docs (Swagger): [http://localhost:8000/docs](http://localhost:8000/docs)
- Health check: [http://localhost:8000/healthz](http://localhost:8000/healthz)

> **VS Code tip:** You can also press **F5** if you add a launch configuration (see [section 10](#10-vs-code-launch-configuration) below).

---

## 8. Run Tests

```powershell
pytest
```

Tests use in-memory fakes for the container provider, so Docker is not required to run them.

To run with verbose output:

```powershell
pytest -v
```

---

## 9. Run Everything with Docker Compose (Optional)

If you prefer to run the Studio itself in a container (closer to production):

```powershell
docker compose up --build
```

This builds the Studio image, starts it on port 8000, and connects to the Docker socket so it can manage session containers.

> **Note:** On Windows with Docker Desktop, the `/var/run/docker.sock` volume mount in `docker-compose.yml` works automatically through the Docker Desktop WSL integration. If you encounter issues, ensure Docker Desktop's WSL integration is enabled.

---

## 10. VS Code Launch Configuration

Create `.vscode/launch.json` to enable **F5** debugging:

```json
{
  "version": "0.2.0",
  "configurations": [
    {
      "name": "Studio App",
      "type": "debugpy",
      "request": "launch",
      "module": "uvicorn",
      "args": ["app.main:app", "--reload", "--port", "8000"],
      "envFile": "${workspaceFolder}/.env",
      "cwd": "${workspaceFolder}",
      "console": "integratedTerminal"
    },
    {
      "name": "Pytest",
      "type": "debugpy",
      "request": "launch",
      "module": "pytest",
      "args": ["-v"],
      "cwd": "${workspaceFolder}",
      "console": "integratedTerminal"
    }
  ]
}
```

After saving, press **F5** and select **Studio App** to start with the debugger attached.

---

## 11. Using the App

1. Open [http://localhost:8000](http://localhost:8000) in your browser.
2. Click **Login with GitHub**. The Studio shows a one-time code and a `github.com/login/device` URL — visit it, paste the code, approve the OAuth app. The Studio polls until login completes.
3. Click **New Session** — this spins up a Docker container with the session agent.
4. Type a prompt like *“Create a todo list app”* in the chat box and press **Send**.
5. The Studio forwards your prompt and a per-request copy of your GitHub token to the session agent, which invokes the Copilot SDK CLI to scaffold and modify the React app, then starts a Vite dev server inside the container.
6. The right-hand panel shows two tabs:
    - **Preview** — the running app, served through the Studio's preview proxy (`/sessions/{id}/preview/{app}/...`)
    - **Code** — a read-only file tree of the worker app's source
7. Continue refining with additional prompts.
8. Use **Export** to download the finished app, or **Delete App** to remove it.
9. Click **Destroy** to shut down the container session when you're done.

### Switching providers at runtime

The header shows a provider badge (DOCKER / ACA). Click it to switch between local Docker and an Azure Container Apps pool without restarting the Studio. The ACA option requires the `ACA_*` values in `.env` and `az login` (see [azuresetup.md](azuresetup.md)).

---

## 12. Project Structure at a Glance

```
GHCP_Portal/
├── app/                  ← FastAPI Studio web app
│   ├── main.py           ← Entry point + lifespan wiring
│   ├── config.py         ← Environment config
│   ├── telemetry.py      ← Structured logging
│   ├── routers/          ← auth, sessions, agent, apps, preview, telemetry
│   ├── services/         ← session_manager, container_orchestrator, github_auth
│   ├── providers/        ← base / docker_provider / aca_provider
│   └── schemas/          ← Pydantic models
├── container/            ← Session container image
│   ├── Dockerfile
│   ├── agent/            ← Node.js session agent + /preview proxy
│   └── template/         ← Pre-baked React+Vite template
├── frontend/             ← Studio browser UI (static)
├── scripts/              ← deploy-aca.ps1, manage-sessions.ps1, ...
├── tests/                ← Pytest test suite
├── docker-compose.yml    ← Full-stack local deployment
├── Dockerfile.studio     ← Studio container image
├── requirements.txt      ← Python dependencies
├── .env.example          ← Environment variable template
└── docs/
    ├── architecture.md   ← System architecture (incl. preview proxy details)
    ├── azuresetup.md     ← Deploying to Azure Container Apps
    └── gettingstarted.md ← This file
```

---

## Troubleshooting

| Problem | Solution |
|---|---|
| `docker` commands fail | Ensure Docker Desktop is running |
| `ModuleNotFoundError` | Activate your venv: `.venv\Scripts\Activate.ps1` |
| Port 8000 in use | Use `uvicorn app.main:app --reload --port 8001` |
| Session container won't start | Check that `ghcp-session-agent:latest` image exists (`docker images`) |
| **Preview shows `Cannot GET /preview/<app>/`** | Your `ghcp-session-agent` image is stale (predates the `/preview/*` route in the agent). Rebuild: `docker build -t ghcp-session-agent:latest ./container`, then destroy and recreate the session in the Studio. |
| **Login button doesn't appear / login fails** | `GITHUB_OAUTH_CLIENT_ID` is missing or wrong in `.env`, or the OAuth app doesn't have *Enable Device Flow* checked. |
| **“Session expired — please login with GitHub again”** | Your GitHub token aged out. Click **Login with GitHub** to refresh it. |
| **Preview iframe is blank** | Hard-refresh the iframe; if still blank, check the uvicorn log for proxy errors. The container's Vite config must have `server.allowedHosts: true`. |
| Tests fail with import errors | Ensure you installed all deps: `pip install -r requirements.txt` |
| `cryptography` wheel build fails on install | Force a binary wheel: `pip install --only-binary=cryptography -r requirements.txt` |
