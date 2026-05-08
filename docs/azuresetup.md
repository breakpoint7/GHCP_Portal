# Azure Setup Guide — Copilot Studio on ACA Dynamic Sessions

This guide walks you through deploying Copilot Studio to Azure using **Azure Container Apps (ACA) Dynamic Sessions** for scalable, isolated container sessions.

## Architecture in Azure

```
Internet
   │
   ▼
┌──────────────────────────────────────┐
│  Azure Container Apps Environment    │
│                                      │
│  ┌────────────────────────────────┐  │
│  │  Studio Web App (Container App)│  │
│  │  - FastAPI backend             │  │
│  │  - Static frontend             │  │
│  │  - System-assigned identity    │  │
│  └────────────┬───────────────────┘  │
│               │                      │
│  ┌────────────▼───────────────────┐  │
│  │  Dynamic Sessions Pool         │  │
│  │  (Custom Container)            │  │
│  │  ┌─────────┐ ┌─────────┐      │  │
│  │  │Session 1│ │Session 2│ ...  │  │
│  │  │Copilot  │ │Copilot  │      │  │
│  │  │SDK +    │ │SDK +    │      │  │
│  │  │React App│ │React App│      │  │
│  │  └─────────┘ └─────────┘      │  │
│  └────────────────────────────────┘  │
│                                      │
│  ┌────────────────────────────────┐  │
│  │  Azure Container Registry      │  │
│  │  (session + studio images)     │  │
│  └────────────────────────────────┘  │
└──────────────────────────────────────┘
```

## Prerequisites

| Requirement | How to install |
|---|---|
| **Azure CLI** | [https://aka.ms/install-azure-cli](https://aka.ms/install-azure-cli) |
| **Docker Desktop** | [https://docker.com/products/docker-desktop](https://docker.com/products/docker-desktop) |
| **Azure subscription** | With permissions to create resource groups, ACR, and Container Apps |
| **GitHub OAuth App** | [Create one](https://github.com/settings/applications/new) with Device Flow enabled |

### Verify prerequisites

```powershell
az --version       # Azure CLI 2.50+
docker --version   # Docker 20+
az login           # Sign in to your Azure account
```

---

## Step 1: Create a GitHub OAuth App

If you haven't already created one for local development:

1. Go to [github.com/settings/applications/new](https://github.com/settings/applications/new)
2. Fill in:
   - **Application name**: `Copilot Studio`
   - **Homepage URL**: `https://your-app.azurecontainerapps.io` (update after deploy)
   - **Authorization callback URL**: `https://your-app.azurecontainerapps.io` (update after deploy)
   - **Enable Device Flow**: ✅ Check this box
3. Click **Register application**
4. Copy the **Client ID** (you'll need it in Step 3)

---

## Step 2: Review Default Configuration

The deployment script uses these defaults. You can override any of them via parameters or environment variables.

| Parameter | Default | Env Var |
|---|---|---|
| `SubscriptionId` | Current `az` subscription | `ACA_SUBSCRIPTION_ID` |
| `ResourceGroup` | `rg-copilot-studio` | `ACA_RESOURCE_GROUP` |
| `Location` | `eastus` | `ACA_LOCATION` |
| `AcrName` | `crcopilotstudio` | `ACA_ACR_NAME` |
| `EnvironmentName` | `cae-copilot-studio` | `ACA_ENVIRONMENT_NAME` |
| `SessionPoolName` | `pool-copilot-sessions` | `ACA_SESSION_POOL_NAME` |
| `StudioAppName` | `ca-copilot-studio` | `ACA_STUDIO_APP_NAME` |
| `GitHubOAuthClientId` | *(required)* | `GITHUB_OAUTH_CLIENT_ID` |

> **Note**: The ACR name must be globally unique and contain only lowercase letters and numbers. Change `crcopilotstudio` if it's already taken.

---

## Step 3: Run the Deployment Script

### PowerShell (Windows)

```powershell
# With parameters
.\scripts\deploy-aca.ps1 `
    -Location "eastus" `
    -GitHubOAuthClientId "Ov23li..."

# Or set env vars and use defaults
$env:GITHUB_OAUTH_CLIENT_ID = "Ov23li..."
.\scripts\deploy-aca.ps1
```

### Bash (macOS / Linux)

```bash
chmod +x scripts/deploy-aca.sh

export GITHUB_OAUTH_CLIENT_ID="Ov23li..."
./scripts/deploy-aca.sh
```

> **Note:** the PowerShell script (`deploy-aca.ps1`) is the source of truth and includes the `--network-status EgressEnabled` flag the Copilot SDK requires. If you use the bash variant, double-check the pool was created with egress enabled (see Troubleshooting).

### What the script creates

The script runs for approximately 5–10 minutes and creates:

1. **Resource group** — `rg-copilot-studio`
2. **Azure Container Registry** (Basic, admin enabled) — stores the session agent and studio images
3. **Session agent image** built directly in ACR (`az acr build` with `--platform linux/amd64`) so it works regardless of your local CPU architecture
4. **Container Apps Environment** — shared networking/logging for all container apps
5. **Dynamic Sessions pool** — custom container pool using the `ghcp-session-agent` image
   - 1 CPU, 2 GB RAM per session
   - Up to 50 concurrent sessions, 5 pre-warmed (`--ready-sessions 5`)
   - 10-minute cooldown before idle sessions are reclaimed
   - **`--network-status EgressEnabled`** — required so the Copilot SDK CLI inside the container can reach `api.github.com` and `api.githubcopilot.com`. Without this, prompts fail with auth errors even though the GitHub token is valid.
6. **Studio image** built in ACR from `Dockerfile.studio`
7. **Studio Container App** — the FastAPI web app with external ingress on port 8000 (1–3 replicas, 0.5 vCPU / 1 GB)
8. **System-assigned managed identity** on the Studio app
9. **Role assignments** — grants both the Studio's managed identity *and the user running the script* the **Azure ContainerApps Session Executor** role on the pool (falls back to *Contributor* if the role isn't available in the tenant). The user assignment lets you run the Studio locally against the cloud pool.

### Script output

When complete, the script prints:

```
================================================================
  Deployment complete!
================================================================

Studio URL:        https://ca-copilot-studio.<region>.azurecontainerapps.io
Session Pool:      pool-copilot-sessions
Pool Endpoint:     https://...

-- .env values for local development with ACA --

CONTAINER_PROVIDER=aca
ACA_SUBSCRIPTION_ID=xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx
ACA_RESOURCE_GROUP=rg-copilot-studio
ACA_SESSION_POOL_NAME=pool-copilot-sessions
ACA_ENDPOINT=https://...
```

---

## Step 4: Update Your GitHub OAuth App

Now that you have the Studio URL, go back to your GitHub OAuth App settings:

1. Go to [github.com/settings/developers](https://github.com/settings/developers)
2. Click your Copilot Studio app
3. Update:
   - **Homepage URL**: `https://ca-copilot-studio.<region>.azurecontainerapps.io`
   - **Authorization callback URL**: `https://ca-copilot-studio.<region>.azurecontainerapps.io`
4. Click **Update application**

---

## Step 5: Verify the Deployment

1. Open the Studio URL from the script output in your browser
2. Click **Login with GitHub** and complete the device flow
3. Click **New Session** — this creates a Dynamic Session in the pool
4. Type a prompt like "Create a to-do app" and press Send
5. The Copilot SDK inside the session container generates the app

---

## Using ACA from Local Development

You can run the Studio locally but use the Azure session pool for containers. Copy the `.env` values from the script output into your `.env` file:

```
CONTAINER_PROVIDER=aca
ACA_SUBSCRIPTION_ID=xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx
ACA_RESOURCE_GROUP=rg-copilot-studio
ACA_SESSION_POOL_NAME=pool-copilot-sessions
ACA_ENDPOINT=https://...
GITHUB_OAUTH_CLIENT_ID=Ov23li...
```

Make sure you're signed in with `az login` so `DefaultAzureCredential` can acquire a token for `https://dynamicsessions.io/.default`. Your user account also needs the *Azure ContainerApps Session Executor* role on the pool — the deploy script grants this automatically when you run it.

Then run the Studio locally:

```powershell
uvicorn app.main:app --reload --reload-dir app --reload-dir frontend
```

You can switch back to the local Docker provider at any time without restarting by clicking the provider badge in the Studio header.

---

## Scaling Configuration

The session pool defaults can be adjusted after deployment:

```powershell
# Increase max sessions
az containerapp sessionpool update `
    --name pool-copilot-sessions `
    --resource-group rg-copilot-studio `
    --max-sessions 100

# Adjust cooldown (seconds before idle session is reclaimed)
az containerapp sessionpool update `
    --name pool-copilot-sessions `
    --resource-group rg-copilot-studio `
    --cooldown-period 300

# Scale the Studio app
az containerapp update `
    --name ca-copilot-studio `
    --resource-group rg-copilot-studio `
    --min-replicas 2 `
    --max-replicas 10
```

---

## Updating the Session Image

When you change the container agent code, **always build a fresh tag** — ACA caches by image digest and re-pushing `:latest` is unreliable.

```powershell
# Pick a unique tag (timestamp keeps things ordered)
$tag = "v" + (Get-Date -Format "yyyyMMddHHmmss")

# Build directly in ACR (no local docker required, always linux/amd64)
az acr build `
    --registry crcopilotstudio `
    --image "ghcp-session-agent:$tag" `
    --platform linux/amd64 `
    ./container

# Point the pool at the new tag
az containerapp sessionpool update `
    --name pool-copilot-sessions `
    --resource-group rg-copilot-studio `
    --image "crcopilotstudio.azurecr.io/ghcp-session-agent:$tag"
```

Updating the Studio image works the same way (using `Dockerfile.studio`):

```powershell
$tag = "v" + (Get-Date -Format "yyyyMMddHHmmss")
az acr build --registry crcopilotstudio --image "copilot-studio:$tag" --file Dockerfile.studio --platform linux/amd64 .
az containerapp update --name ca-copilot-studio --resource-group rg-copilot-studio `
    --image "crcopilotstudio.azurecr.io/copilot-studio:$tag"
```

---

## Monitoring

### View Studio app logs

```powershell
az containerapp logs show `
    --name ca-copilot-studio `
    --resource-group rg-copilot-studio `
    --follow
```

### View session pool metrics

```powershell
# Check active sessions
az containerapp sessionpool show `
    --name pool-copilot-sessions `
    --resource-group rg-copilot-studio `
    --query "properties"
```

### Azure Portal

Navigate to the resource group `rg-copilot-studio` in the [Azure Portal](https://portal.azure.com) to see all resources, metrics, and logs.

---

## Teardown

To delete all Azure resources:

```powershell
.\scripts\teardown-aca.ps1
```

This prompts for confirmation, then deletes the entire resource group and all resources inside it.

---

## Troubleshooting

| Problem | Solution |
|---|---|
| ACR name already taken | Change `-AcrName` to a unique name (lowercase, no dashes) |
| `az containerapp sessionpool create` fails | Ensure the `Microsoft.App` provider is registered: `az provider register -n Microsoft.App --wait` |
| Sessions fail to start | Check session pool logs in Azure Portal → Container Apps Environment → Logs |
| Studio can't reach session pool | Verify the Studio's managed identity has the *Azure ContainerApps Session Executor* role on the pool |
| Local Studio gets `403 Forbidden` from the pool | Your user needs the same role on the pool. The deploy script does this; if you skipped it, run: `az role assignment create --role "Azure ContainerApps Session Executor" --assignee <your-user-id> --scope <pool-id>` |
| GitHub login fails in Azure | Update the OAuth App's callback URL to the deployed Studio FQDN |
| Prompts fail with Copilot auth errors despite a valid token | The pool must be created with `--network-status EgressEnabled`. If yours wasn't, recreate it: delete the pool and re-run `deploy-aca.ps1`, or run `az containerapp sessionpool update --name pool-copilot-sessions --resource-group rg-copilot-studio --network-status EgressEnabled`. Verify with `scripts/check-aca-telemetry.ps1`. |
| Pool seems to be running stale code after an update | Use a unique tag (e.g. timestamp) instead of `:latest` — ACA caches by digest. See *Updating the Session Image*. |
| Preview iframe shows `Cannot GET /preview/<app>/` | The pool image is outdated and doesn't have the `/preview/*` route in the agent. Rebuild and update: see *Updating the Session Image*. |
| Preview iframe is blank | Confirm the worker app's `vite.config.js` has `server.allowedHosts: true` and `server.hmr: false` (HMR's WebSocket upgrade isn't supported through the ACA proxy). |
| `CONTAINER_PROVIDER=aca` not working locally | Ensure you copied all `ACA_*` values from the deploy output to `.env` and that you're logged in with `az login` so `DefaultAzureCredential` can acquire a token. |

---

## Cost Considerations

| Resource | Approximate cost |
|---|---|
| Container Registry (Basic) | ~$5/month |
| Container Apps Environment | Included (consumption plan) |
| Studio App (0.5 vCPU, 1 GB) | ~$15–30/month (depends on traffic) |
| Session Pool | Pay-per-use based on active sessions (vCPU-seconds + memory-seconds) |

Dynamic Sessions are billed only while active, so idle costs are minimal. See [Azure Container Apps pricing](https://azure.microsoft.com/pricing/details/container-apps/) for current rates.
