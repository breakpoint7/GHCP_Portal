# ────────────────────────────────────────────────────────────────────────────
# deploy-aca.ps1 — Provision Azure Container Apps Dynamic Sessions environment
#                  for Copilot Studio
#
# Features:
#   - Idempotent: safe to re-run — skips resources that already exist,
#     repairs ones that failed
#   - Fails fast: stops on any critical error instead of pushing forward
#   - Retries: handles ACR DNS propagation and transient failures
#
# Prerequisites:
#   - Azure CLI (az) installed and logged in
#   - Docker CLI (for building/pushing the session image)
#   - A GitHub OAuth App client ID (for user authentication)
#
# Usage:
#   .\scripts\deploy-aca.ps1 -GitHubOAuthClientId "Ov23li..."
#   .\scripts\deploy-aca.ps1 -Location "westus2" -ResourceGroup "my-rg" -GitHubOAuthClientId "Ov23li..."
# ────────────────────────────────────────────────────────────────────────────

param(
    [string]$SubscriptionId = $env:ACA_SUBSCRIPTION_ID,
    [string]$ResourceGroup = $(if ($env:ACA_RESOURCE_GROUP) { $env:ACA_RESOURCE_GROUP } else { "rg-copilot-studio" }),
    [string]$Location = $(if ($env:ACA_LOCATION) { $env:ACA_LOCATION } else { "eastus" }),
    [string]$AcrName = $(if ($env:ACA_ACR_NAME) { $env:ACA_ACR_NAME } else { "crcopilotstudio" }),
    [string]$EnvironmentName = $(if ($env:ACA_ENVIRONMENT_NAME) { $env:ACA_ENVIRONMENT_NAME } else { "cae-copilot-studio" }),
    [string]$SessionPoolName = $(if ($env:ACA_SESSION_POOL_NAME) { $env:ACA_SESSION_POOL_NAME } else { "pool-copilot-sessions" }),
    [string]$StudioAppName = $(if ($env:ACA_STUDIO_APP_NAME) { $env:ACA_STUDIO_APP_NAME } else { "ca-copilot-studio" }),
    [string]$AppInsightsName = $(if ($env:ACA_APP_INSIGHTS_NAME) { $env:ACA_APP_INSIGHTS_NAME } else { "ai-copilot-studio" }),
    [string]$GitHubOAuthClientId = $env:GITHUB_OAUTH_CLIENT_ID
)

$ErrorActionPreference = "Stop"

# ── Helper functions ───────────────────────────────────────────────────────

function Write-Step($msg) { Write-Host "[INFO]  $msg" -ForegroundColor Green }
function Write-Warn($msg) { Write-Host "[WARN]  $msg" -ForegroundColor Yellow }
function Write-Err($msg)  { Write-Host "[ERROR] $msg" -ForegroundColor Red }

function Test-ResourceExists($type, $name, $rg) {
    try {
        switch ($type) {
            "group"        { az group show --name $name --output none 2>$null; return $LASTEXITCODE -eq 0 }
            "acr"          { az acr show --name $name --output none 2>$null; return $LASTEXITCODE -eq 0 }
            "env"          { az containerapp env show --name $name --resource-group $rg --output none 2>$null; return $LASTEXITCODE -eq 0 }
            "sessionpool"  { az containerapp sessionpool show --name $name --resource-group $rg --output none 2>$null; return $LASTEXITCODE -eq 0 }
            "containerapp" { az containerapp show --name $name --resource-group $rg --output none 2>$null; return $LASTEXITCODE -eq 0 }
        }
    } catch { return $false }
    return $false
}

function Wait-AcrLogin($acrName, $maxRetries = 10, $delaySec = 15) {
    for ($i = 1; $i -le $maxRetries; $i++) {
        Write-Step "ACR login attempt $i of $maxRetries..."
        az acr login --name $acrName 2>$null
        if ($LASTEXITCODE -eq 0) {
            Write-Step "ACR login successful."
            return
        }
        if ($i -lt $maxRetries) {
            Write-Warn "ACR not ready yet - waiting ${delaySec}s for DNS propagation..."
            Start-Sleep -Seconds $delaySec
        }
    }
    Write-Err "Failed to login to ACR after $maxRetries attempts."
    throw "ACR login failed. The registry may still be provisioning. Try again in a minute."
}

function Assert-Success($stepName) {
    if ($LASTEXITCODE -ne 0) {
        Write-Err "$stepName failed (exit code $LASTEXITCODE)."
        throw "$stepName failed. Fix the error above and re-run the script."
    }
}

# ── Pre-flight checks ──────────────────────────────────────────────────────
if (-not (Get-Command az -ErrorAction SilentlyContinue)) {
    throw "Azure CLI (az) not found. Install: https://aka.ms/install-azure-cli"
}
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    throw "Docker CLI not found."
}
if (-not $GitHubOAuthClientId) {
    throw "GitHubOAuthClientId is required. Pass -GitHubOAuthClientId or set GITHUB_OAUTH_CLIENT_ID env var."
}

if (-not $SubscriptionId) {
    $SubscriptionId = (az account show --query id -o tsv 2>$null)
    if (-not $SubscriptionId) {
        throw "No Azure subscription found. Run 'az login' first or pass -SubscriptionId."
    }
}
Write-Step "Using subscription: $SubscriptionId"
az account set --subscription $SubscriptionId
Assert-Success "Set subscription"

# Ensure Microsoft.App provider is registered
Write-Step "Ensuring Microsoft.App provider is registered..."
az provider register -n Microsoft.App --wait --output none 2>$null

$SessionImageName = "ghcp-session-agent"
$SessionImageTag = "latest"

# ── 1. Resource Group ──────────────────────────────────────────────────────
if (Test-ResourceExists "group" $ResourceGroup) {
    Write-Step "Resource group '$ResourceGroup' already exists - skipping."
} else {
    Write-Step "Creating resource group: $ResourceGroup in $Location"
    az group create --name $ResourceGroup --location $Location --output none
    Assert-Success "Create resource group"
}

# ── 2. Azure Container Registry ───────────────────────────────────────────
if (Test-ResourceExists "acr" $AcrName) {
    Write-Step "ACR '$AcrName' already exists - skipping creation."
} else {
    Write-Step "Creating Azure Container Registry: $AcrName"
    az acr create `
        --resource-group $ResourceGroup `
        --name $AcrName `
        --sku Basic `
        --admin-enabled true `
        --output none
    Assert-Success "Create ACR"
}

$AcrLoginServer = (az acr show --name $AcrName --query loginServer -o tsv)
Write-Step "ACR login server: $AcrLoginServer"

# Build session agent image directly in ACR (ensures linux/amd64)
$FullImage = "${AcrLoginServer}/${SessionImageName}:${SessionImageTag}"
Write-Step "Building session image in ACR: $FullImage"
az acr build `
    --registry $AcrName `
    --image "${SessionImageName}:${SessionImageTag}" `
    --platform linux/amd64 `
    ./container
Assert-Success "ACR build (session agent)"

# Verify the image exists in ACR
Write-Step "Verifying image in ACR..."
$manifest = az acr repository show-tags --name $AcrName --repository $SessionImageName --output tsv 2>$null
if (-not $manifest) {
    Write-Err "Image '$FullImage' not found in ACR after push."
    throw "Image push verification failed. Check ACR permissions and try again."
}
Write-Step "Image verified in ACR."

# ── 3. Container Apps Environment ─────────────────────────────────────────
if (Test-ResourceExists "env" $EnvironmentName $ResourceGroup) {
    Write-Step "Container Apps Environment '$EnvironmentName' already exists - skipping."
} else {
    Write-Step "Creating Container Apps Environment: $EnvironmentName"
    az containerapp env create `
        --name $EnvironmentName `
        --resource-group $ResourceGroup `
        --location $Location `
        --output none
    Assert-Success "Create Container Apps Environment"
}

# ── 4. Dynamic Sessions Pool ─────────────────────────────────────────────
$AcrUsername = (az acr credential show --name $AcrName --query username -o tsv)
$AcrPassword = (az acr credential show --name $AcrName --query "passwords[0].value" -o tsv)

$poolExists = Test-ResourceExists "sessionpool" $SessionPoolName $ResourceGroup
$poolNeedsRepair = $false

if ($poolExists) {
    # Check if the pool is healthy (has an endpoint)
    $poolStatus = az containerapp sessionpool show `
        --name $SessionPoolName `
        --resource-group $ResourceGroup `
        --query "properties.poolManagementEndpoint" -o tsv 2>$null
    if ($poolStatus) {
        Write-Step "Session pool '$SessionPoolName' already exists and is healthy - skipping."
    } else {
        Write-Warn "Session pool exists but appears unhealthy - will delete and recreate."
        $poolNeedsRepair = $true
    }
} else {
    $poolNeedsRepair = $true
}

if ($poolNeedsRepair) {
    if ($poolExists) {
        Write-Step "Deleting broken session pool..."
        az containerapp sessionpool delete `
            --name $SessionPoolName `
            --resource-group $ResourceGroup `
            --yes --output none 2>$null
        Start-Sleep -Seconds 10
    }

    Write-Step "Creating Dynamic Sessions pool: $SessionPoolName"
    az containerapp sessionpool create `
        --name $SessionPoolName `
        --resource-group $ResourceGroup `
        --environment $EnvironmentName `
        --location $Location `
        --container-type "CustomContainer" `
        --image $FullImage `
        --registry-server $AcrLoginServer `
        --registry-username $AcrUsername `
        --registry-password $AcrPassword `
        --cpu 1.0 `
        --memory 2.0Gi `
        --max-sessions 50 `
        --ready-sessions 5 `
        --cooldown-period 600 `
        --target-port 8080 `
        --network-status EgressEnabled `
        --output none
    Assert-Success "Create session pool"
}

$SessionPoolEndpoint = (az containerapp sessionpool show `
    --name $SessionPoolName `
    --resource-group $ResourceGroup `
    --query "properties.poolManagementEndpoint" -o tsv)

if (-not $SessionPoolEndpoint) {
    Write-Err "Session pool created but no endpoint returned."
    throw "Session pool provisioning may have failed. Check the Azure portal and re-run."
}

Write-Step "Session pool endpoint: $SessionPoolEndpoint"

# ── 4b. Application Insights (workspace-based) ───────────────────────
Write-Step "Ensuring Application Insights resource: $AppInsightsName"
az extension add --name application-insights --only-show-errors --output none 2>$null

# Discover the Log Analytics workspace that the ACA environment is wired to
# (created automatically when the env was provisioned). Falls back to the
# first workspace in the RG, then to no workspace (classic AI) if none exist.
$envWorkspaceCustomerId = az containerapp env show `
    --name $EnvironmentName `
    --resource-group $ResourceGroup `
    --query "properties.appLogsConfiguration.logAnalyticsConfiguration.customerId" -o tsv 2>$null

$WorkspaceId = $null
if ($envWorkspaceCustomerId) {
    $WorkspaceId = az monitor log-analytics workspace list `
        --resource-group $ResourceGroup `
        --query "[?customerId=='$envWorkspaceCustomerId'].id | [0]" -o tsv 2>$null
}
if (-not $WorkspaceId) {
    $WorkspaceId = az monitor log-analytics workspace list `
        --resource-group $ResourceGroup `
        --query "[0].id" -o tsv 2>$null
}

$aiExists = az monitor app-insights component show `
    --app $AppInsightsName --resource-group $ResourceGroup --query name -o tsv 2>$null
if ($aiExists) {
    Write-Step "Application Insights '$AppInsightsName' already exists - skipping creation."
} else {
    if ($WorkspaceId) {
        Write-Step "Creating workspace-based Application Insights backed by: $($WorkspaceId.Split('/')[-1])"
        az monitor app-insights component create `
            --app $AppInsightsName `
            --resource-group $ResourceGroup `
            --location $Location `
            --workspace $WorkspaceId `
            --output none
    } else {
        Write-Warn "No Log Analytics workspace found in '$ResourceGroup'; creating classic Application Insights."
        az monitor app-insights component create `
            --app $AppInsightsName `
            --resource-group $ResourceGroup `
            --location $Location `
            --output none
    }
    Assert-Success "Create Application Insights"
}

$AppInsightsConnectionString = az monitor app-insights component show `
    --app $AppInsightsName --resource-group $ResourceGroup --query connectionString -o tsv
if (-not $AppInsightsConnectionString) {
    Write-Warn "Application Insights connection string not available; Studio will start without telemetry export."
}

# ── 5. Studio Web App (Container App) ────────────────────────────────────
$StudioImage = "${AcrLoginServer}/copilot-studio:latest"
Write-Step "Building Studio image in ACR..."
az acr build `
    --registry $AcrName `
    --image "copilot-studio:latest" `
    --platform linux/amd64 `
    --file Dockerfile.studio `
    .
Assert-Success "ACR build (Studio)"

if (Test-ResourceExists "containerapp" $StudioAppName $ResourceGroup) {
    Write-Step "Studio app '$StudioAppName' already exists - updating image and env vars."
    az containerapp update `
        --name $StudioAppName `
        --resource-group $ResourceGroup `
        --image $StudioImage `
        --set-env-vars `
            "CONTAINER_PROVIDER=aca" `
            "ACA_ENDPOINT=$SessionPoolEndpoint" `
            "ACA_RESOURCE_GROUP=$ResourceGroup" `
            "ACA_SESSION_POOL_NAME=$SessionPoolName" `
            "ACA_SUBSCRIPTION_ID=$SubscriptionId" `
            "GITHUB_OAUTH_CLIENT_ID=$GitHubOAuthClientId" `
            "APPLICATIONINSIGHTS_CONNECTION_STRING=$AppInsightsConnectionString" `
            "LOG_LEVEL=INFO" `
        --output none
    Assert-Success "Update Studio app"
} else {
    Write-Step "Creating Studio Container App: $StudioAppName"
    az containerapp create `
        --name $StudioAppName `
        --resource-group $ResourceGroup `
        --environment $EnvironmentName `
        --image $StudioImage `
        --registry-server $AcrLoginServer `
        --registry-username $AcrUsername `
        --registry-password $AcrPassword `
        --target-port 8000 `
        --ingress external `
        --min-replicas 1 `
        --max-replicas 3 `
        --cpu 0.5 `
        --memory 1.0Gi `
        --env-vars `
            "CONTAINER_PROVIDER=aca" `
            "ACA_ENDPOINT=$SessionPoolEndpoint" `
            "ACA_RESOURCE_GROUP=$ResourceGroup" `
            "ACA_SESSION_POOL_NAME=$SessionPoolName" `
            "ACA_SUBSCRIPTION_ID=$SubscriptionId" `
            "GITHUB_OAUTH_CLIENT_ID=$GitHubOAuthClientId" `
            "APPLICATIONINSIGHTS_CONNECTION_STRING=$AppInsightsConnectionString" `
            "LOG_LEVEL=INFO" `
        --output none
    Assert-Success "Create Studio app"
}

$StudioFqdn = (az containerapp show `
    --name $StudioAppName `
    --resource-group $ResourceGroup `
    --query "properties.configuration.ingress.fqdn" -o tsv)

# ── 6. Enable Managed Identity ──────────────────────────────────────────
Write-Step "Ensuring system-assigned managed identity on Studio app..."
$IdentityPrincipal = (az containerapp identity assign `
    --name $StudioAppName `
    --resource-group $ResourceGroup `
    --system-assigned `
    --query principalId -o tsv)
Assert-Success "Assign managed identity"

Write-Step "Granting Studio managed identity access to session pool..."
$SessionPoolId = (az containerapp sessionpool show `
    --name $SessionPoolName `
    --resource-group $ResourceGroup `
    --query id -o tsv)

# Try the specific role first, fall back to Contributor
$roleAssigned = $false
foreach ($role in @("Azure ContainerApps Session Executor", "Contributor")) {
    $existing = az role assignment list --assignee $IdentityPrincipal --scope $SessionPoolId --role $role --query "[0].id" -o tsv 2>$null
    if ($existing) {
        Write-Step "Role '$role' already assigned - skipping."
        $roleAssigned = $true
        break
    }
    az role assignment create --role $role --assignee $IdentityPrincipal --scope $SessionPoolId --output none 2>$null
    if ($LASTEXITCODE -eq 0) {
        Write-Step "Assigned role: $role"
        $roleAssigned = $true
        break
    }
}
if (-not $roleAssigned) {
    Write-Warn "Could not assign role - you may need to do this manually in the Azure portal."
}

# ── 7. Grant current user access for local development ──────────────────
Write-Step "Granting current user access to session pool (for local development)..."
$currentUserId = az ad signed-in-user show --query id -o tsv 2>$null
if ($currentUserId) {
    $userRoleAssigned = $false
    foreach ($role in @("Azure ContainerApps Session Executor", "Contributor")) {
        $existing = az role assignment list --assignee $currentUserId --scope $SessionPoolId --role $role --query "[0].id" -o tsv 2>$null
        if ($existing) {
            Write-Step "Current user already has '$role' on session pool - skipping."
            $userRoleAssigned = $true
            break
        }
        az role assignment create --role $role --assignee $currentUserId --scope $SessionPoolId --output none 2>$null
        if ($LASTEXITCODE -eq 0) {
            Write-Step "Assigned '$role' to current user ($currentUserId)."
            $userRoleAssigned = $true
            break
        }
    }
    if (-not $userRoleAssigned) {
        Write-Warn "Could not assign role to current user. You may get 403 errors when running locally."
    }
} else {
    Write-Warn "Could not determine current user. To run locally against ACA, grant yourself access:"
    Write-Warn "  az role assignment create --role Contributor --assignee <your-user-id> --scope $SessionPoolId"
}

# ── Done ─────────────────────────────────────────────────────────────────
Write-Host ""
Write-Host "================================================================" -ForegroundColor Cyan
Write-Host "  Deployment complete!" -ForegroundColor Green
Write-Host "================================================================" -ForegroundColor Cyan
Write-Host ""
Write-Host "Studio URL:        https://$StudioFqdn"
Write-Host "Session Pool:      $SessionPoolName"
Write-Host "Pool Endpoint:     $SessionPoolEndpoint"
Write-Host "App Insights:      $AppInsightsName"
Write-Host ""
Write-Host "-- .env values for local development with ACA --" -ForegroundColor Yellow
Write-Host ""
Write-Host "CONTAINER_PROVIDER=aca"
Write-Host "ACA_SUBSCRIPTION_ID=$SubscriptionId"
Write-Host "ACA_RESOURCE_GROUP=$ResourceGroup"
Write-Host "ACA_SESSION_POOL_NAME=$SessionPoolName"
Write-Host "ACA_ENDPOINT=$SessionPoolEndpoint"
Write-Host ""
Write-Host "-- Next steps --" -ForegroundColor Yellow
Write-Host "1. Update your GitHub OAuth App callback URL to:"
Write-Host "   https://$StudioFqdn"
Write-Host "2. Set GITHUB_OAUTH_CLIENT_ID on the Container App if not set:"
Write-Host "   az containerapp update --name $StudioAppName ``"
Write-Host "     --resource-group $ResourceGroup ``"
Write-Host "     --set-env-vars GITHUB_OAUTH_CLIENT_ID=<your-client-id>"
Write-Host ""
Write-Host "-- Granting other users access --" -ForegroundColor Yellow
Write-Host "To let other users run the Studio locally against ACA, grant them"
Write-Host "access to the session pool:"
Write-Host "  az role assignment create ``"
Write-Host "    --role Contributor ``"
Write-Host "    --assignee <user-object-id-or-email> ``"
Write-Host "    --scope $SessionPoolId"
Write-Host ""
