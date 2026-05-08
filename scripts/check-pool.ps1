# ────────────────────────────────────────────────────────────────────────────
# check-pool.ps1 — Quick health check for the ACA Dynamic Sessions pool
#
# Usage:
#   .\scripts\check-pool.ps1
#   .\scripts\check-pool.ps1 -ResourceGroup "my-rg" -SessionPoolName "my-pool"
# ────────────────────────────────────────────────────────────────────────────

param(
    [string]$ResourceGroup = $(if ($env:ACA_RESOURCE_GROUP) { $env:ACA_RESOURCE_GROUP } else { "rg-copilot-studio" }),
    [string]$SessionPoolName = $(if ($env:ACA_SESSION_POOL_NAME) { $env:ACA_SESSION_POOL_NAME } else { "pool-copilot-sessions" })
)

$ErrorActionPreference = "Stop"

function Write-Ok($msg)   { Write-Host "  [OK]    $msg" -ForegroundColor Green }
function Write-Warn($msg) { Write-Host "  [WARN]  $msg" -ForegroundColor Yellow }
function Write-Fail($msg) { Write-Host "  [FAIL]  $msg" -ForegroundColor Red }
function Write-Info($msg)  { Write-Host "  [INFO]  $msg" -ForegroundColor Cyan }

Write-Host ""
Write-Host "======================================================" -ForegroundColor Cyan
Write-Host "  ACA Dynamic Sessions Pool — Health Check" -ForegroundColor Cyan
Write-Host "======================================================" -ForegroundColor Cyan
Write-Host ""

# ── 1. Check pool exists ───────────────────────────────────────────────────
Write-Host "1. Pool existence" -ForegroundColor White
$pool = az containerapp sessionpool show `
    --name $SessionPoolName `
    --resource-group $ResourceGroup `
    --output json 2>$null | ConvertFrom-Json

if (-not $pool) {
    Write-Fail "Session pool '$SessionPoolName' not found in resource group '$ResourceGroup'."
    Write-Host ""
    exit 1
}
Write-Ok "Pool '$SessionPoolName' found."

# ── 2. Provisioning state ─────────────────────────────────────────────────
Write-Host ""
Write-Host "2. Provisioning state" -ForegroundColor White
$state = $pool.properties.provisioningState
if ($state -eq "Succeeded") {
    Write-Ok "Provisioning state: $state"
} elseif ($state -eq "InProgress") {
    Write-Warn "Provisioning state: $state (still deploying, wait a few minutes)"
} else {
    Write-Fail "Provisioning state: $state"
}

# ── 3. Configuration ──────────────────────────────────────────────────────
Write-Host ""
Write-Host "3. Configuration" -ForegroundColor White
$containers = $pool.properties.customContainerTemplate.containers
$image = if ($containers -and $containers.Count -gt 0) { $containers[0].image } else { "unknown" }
$cpu = if ($containers -and $containers.Count -gt 0) { $containers[0].resources.cpu } else { "?" }
$memory = if ($containers -and $containers.Count -gt 0) { $containers[0].resources.memory } else { "?" }

# Pool scaling and lifecycle config
$maxSessions = $pool.properties.scaleConfiguration.maxConcurrentSessions
$readySessions = $pool.properties.scaleConfiguration.readySessionInstances
$cooldown = $pool.properties.dynamicPoolConfiguration.lifecycleConfiguration.cooldownPeriodInSeconds

Write-Info "Image:            $image"
Write-Info "CPU / Memory:     $cpu vCPU / $memory"
Write-Info "Max sessions:     $maxSessions"
Write-Info "Ready instances:  $readySessions"
Write-Info "Cooldown:         ${cooldown}s"

# Parse ACR name and repo from image to get version details
if ($image -and $image -ne "unknown") {
    try {
        $imageParts = $image -split '/'
        $acrServer = $imageParts[0]
        $acrName = $acrServer -replace '\.azurecr\.io$', ''
        $repoAndTag = ($imageParts[1..($imageParts.Count - 1)]) -join '/'
        $repoParts = $repoAndTag -split ':'
        $repoName = $repoParts[0]
        $tag = if ($repoParts.Count -gt 1) { $repoParts[1] } else { "latest" }

        $manifest = az acr manifest show-metadata `
            --registry $acrName `
            --name "${repoName}:${tag}" `
            --output json 2>$null | ConvertFrom-Json

        if ($manifest) {
            $createdOn = $manifest.createdTime
            $digest = $manifest.digest
            $arch = $manifest.architecture
            $os = $manifest.os
            $size = [math]::Round($manifest.imageSize / 1MB, 1)
            Write-Info "Tag:              $tag"
            Write-Info "Digest:           $($digest.Substring(0, 19))..."
            Write-Info "Platform:         $os/$arch"
            Write-Info "Image size:       ${size} MB"
            Write-Info "Last pushed:      $createdOn"
        }
    } catch {
        Write-Warn "Could not fetch image details from ACR."
    }
}

# ── 4. Pool endpoint ──────────────────────────────────────────────────────
Write-Host ""
Write-Host "4. Pool endpoint" -ForegroundColor White
$endpoint = $pool.properties.poolManagementEndpoint
if ($endpoint) {
    Write-Ok "Endpoint: $endpoint"
} else {
    Write-Fail "No endpoint available — pool may not be fully provisioned."
}

# ── 5. Metrics (session counts) ──────────────────────────────────────────
Write-Host ""
Write-Host "5. Session metrics" -ForegroundColor White

$metricNames = @(
    @{ Name = "PoolReadyPodCount";     Label = "Ready sessions" },
    @{ Name = "PoolExecutingPodCount"; Label = "Executing sessions" },
    @{ Name = "PoolPendingPodCount";   Label = "Creating sessions" }
)

$poolId = $pool.id
foreach ($m in $metricNames) {
    try {
        $value = az monitor metrics list `
            --resource $poolId `
            --metric $m.Name `
            --interval PT1M `
            --aggregation Total `
            --query "value[0].timeseries[0].data[-1].total" `
            -o tsv 2>$null
        if ($null -eq $value -or $value -eq "") { $value = "0" }
        $label = $m.Label.PadRight(22)
        if ([int]$value -gt 0) {
            Write-Ok "${label}: $value"
        } else {
            Write-Info "${label}: $value"
        }
    } catch {
        Write-Warn "$($m.Label): (metrics not available yet)"
    }
}

# ── 6. Role assignments ──────────────────────────────────────────────────
Write-Host ""
Write-Host "6. Role assignments" -ForegroundColor White
$roles = az role assignment list --scope $poolId --output json 2>$null | ConvertFrom-Json
if ($roles -and $roles.Count -gt 0) {
    foreach ($r in $roles) {
        $principal = if ($r.principalName) { $r.principalName } else { $r.principalId.Substring(0, 8) + "..." }
        Write-Info "$($r.roleDefinitionName.PadRight(42)) -> $principal"
    }
} else {
    Write-Warn "No role assignments found. Users may get 403 errors."
}

# ── 7. Live probe ────────────────────────────────────────────────────────
Write-Host ""
Write-Host "7. Live health probe" -ForegroundColor White
if ($endpoint) {
    try {
        $probeResult = .\.venv\Scripts\python.exe -c "
from azure.identity import DefaultAzureCredential
import requests, sys
try:
    c = DefaultAzureCredential()
    t = c.get_token('https://dynamicsessions.io/.default')
    r = requests.get('$endpoint/health', params={'identifier': 'health-check-probe'}, headers={'Authorization': f'Bearer {t.token}'}, timeout=30)
    print(f'{r.status_code}|{r.text[:200]}')
except Exception as e:
    print(f'ERROR|{e}')
" 2>$null
        $parts = $probeResult -split '\|', 2
        $statusCode = $parts[0]
        $body = $parts[1]

        if ($statusCode -eq "200") {
            Write-Ok "Health probe returned 200: $body"
        } elseif ($statusCode -eq "429") {
            Write-Warn "Health probe returned 429 (pool busy, no ready sessions): $body"
        } elseif ($statusCode -eq "403") {
            Write-Fail "Health probe returned 403 (authentication/authorization issue)"
            Write-Info "Ensure you have 'Azure ContainerApps Session Executor' role on the pool."
        } else {
            Write-Warn "Health probe returned ${statusCode}: $body"
        }
    } catch {
        Write-Warn "Could not run live probe (azure-identity may not be installed)."
    }
} else {
    Write-Warn "Skipped — no endpoint available."
}

# ── Summary ──────────────────────────────────────────────────────────────
Write-Host ""
Write-Host "======================================================" -ForegroundColor Cyan
if ($state -eq "Succeeded" -and $endpoint) {
    Write-Host "  Pool is healthy and ready." -ForegroundColor Green
} elseif ($state -eq "InProgress") {
    Write-Host "  Pool is still provisioning. Try again in a few minutes." -ForegroundColor Yellow
} else {
    Write-Host "  Pool has issues. Check errors above." -ForegroundColor Red
}
Write-Host "======================================================" -ForegroundColor Cyan
Write-Host ""
