# ────────────────────────────────────────────────────────────────────────────
# manage-sessions.ps1 — List and kill ACA Dynamic Sessions
#
# Usage:
#   .\scripts\manage-sessions.ps1                    # List executing sessions
#   .\scripts\manage-sessions.ps1 -Kill              # Kill all executing sessions
#   .\scripts\manage-sessions.ps1 -Kill -Identifier "abc123"  # Kill a specific session
# ────────────────────────────────────────────────────────────────────────────

param(
    [string]$ResourceGroup = $(if ($env:ACA_RESOURCE_GROUP) { $env:ACA_RESOURCE_GROUP } else { "rg-copilot-studio" }),
    [string]$SessionPoolName = $(if ($env:ACA_SESSION_POOL_NAME) { $env:ACA_SESSION_POOL_NAME } else { "pool-copilot-sessions" }),
    [switch]$Kill,
    [string]$Identifier
)

$ErrorActionPreference = "Stop"

function Write-Ok($msg)   { Write-Host "  [OK]    $msg" -ForegroundColor Green }
function Write-Info($msg)  { Write-Host "  [INFO]  $msg" -ForegroundColor Cyan }
function Write-Warn($msg)  { Write-Host "  [WARN]  $msg" -ForegroundColor Yellow }
function Write-Err($msg)   { Write-Host "  [FAIL]  $msg" -ForegroundColor Red }

# ── Get pool endpoint ──────────────────────────────────────────────────────
$endpoint = az containerapp sessionpool show `
    --name $SessionPoolName `
    --resource-group $ResourceGroup `
    --query "properties.poolManagementEndpoint" -o tsv 2>$null

if (-not $endpoint) {
    Write-Err "Session pool '$SessionPoolName' not found or has no endpoint."
    exit 1
}

# ── Get Azure token ────────────────────────────────────────────────────────
$token = (az account get-access-token --resource https://dynamicsessions.io --query accessToken -o tsv)
if (-not $token) {
    Write-Err "Failed to get Azure token. Run 'az login' first."
    exit 1
}

$headers = @{
    Authorization  = "Bearer $token"
    "Content-Type" = "application/json"
}

# ── Get metrics ────────────────────────────────────────────────────────────
Write-Host ""
Write-Host "======================================================" -ForegroundColor Cyan
Write-Host "  ACA Session Manager — $SessionPoolName" -ForegroundColor Cyan
Write-Host "======================================================" -ForegroundColor Cyan
Write-Host ""

$poolId = az containerapp sessionpool show `
    --name $SessionPoolName `
    --resource-group $ResourceGroup `
    --query id -o tsv

$ready = az monitor metrics list --resource $poolId --metric PoolReadyPodCount --interval PT1M --aggregation Total --query "value[0].timeseries[0].data[-1].total" -o tsv 2>$null
$executing = az monitor metrics list --resource $poolId --metric PoolExecutingPodCount --interval PT1M --aggregation Total --query "value[0].timeseries[0].data[-1].total" -o tsv 2>$null
$creating = az monitor metrics list --resource $poolId --metric PoolPendingPodCount --interval PT1M --aggregation Total --query "value[0].timeseries[0].data[-1].total" -o tsv 2>$null

Write-Info "Endpoint:     $endpoint"
Write-Info "Ready:        $ready"
Write-Info "Executing:    $executing"
Write-Info "Creating:     $creating"
Write-Host ""

# ── Kill specific session ──────────────────────────────────────────────────
if ($Kill -and $Identifier) {
    Write-Host "Stopping session: $Identifier" -ForegroundColor Yellow
    try {
        $resp = Invoke-RestMethod -Method POST `
            -Uri "$endpoint/.management/stopSession?api-version=2025-10-02-preview&identifier=$Identifier" `
            -Headers $headers `
            -ErrorAction Stop
        Write-Ok "Session '$Identifier' stopped: $resp"
    } catch {
        $status = $_.Exception.Response.StatusCode.value__
        Write-Err "Failed to stop session '$Identifier' (HTTP $status): $_"
    }
    exit 0
}

# ── Kill all sessions ──────────────────────────────────────────────────────
if ($Kill) {
    if ([int]$executing -eq 0) {
        Write-Info "No executing sessions to kill."
        exit 0
    }

    Write-Warn "ACA Dynamic Sessions does not expose an API to list active session identifiers."
    Write-Warn "Available options to clean up $executing executing session(s):"
    Write-Host ""
    Write-Host "  [1] Reduce cooldown to 60s (sessions terminate when idle)" -ForegroundColor White
    Write-Host "  [2] Delete and recreate the pool (kills everything immediately)" -ForegroundColor White
    Write-Host "  [3] Cancel" -ForegroundColor White
    Write-Host ""

    $choice = Read-Host "Select option (1/2/3)"

    switch ($choice) {
        "1" {
            az containerapp sessionpool update `
                --name $SessionPoolName `
                --resource-group $ResourceGroup `
                --cooldown-period 60 `
                --output none
            Write-Ok "Cooldown reduced to 60s. Idle sessions will terminate within a minute."
            Write-Info "Restore cooldown later:"
            Write-Info "  az containerapp sessionpool update --name $SessionPoolName --resource-group $ResourceGroup --cooldown-period 300"
        }
        "2" {
            $confirm = Read-Host "This will DELETE the pool and ALL sessions. Type 'yes' to confirm"
            if ($confirm -eq "yes") {
                Write-Step "Deleting session pool..."
                az containerapp sessionpool delete `
                    --name $SessionPoolName `
                    --resource-group $ResourceGroup `
                    --yes --output none
                Write-Ok "Pool deleted. All sessions terminated."
                Write-Info "Recreate with: .\scripts\deploy-aca.ps1"
            } else {
                Write-Warn "Aborted."
            }
        }
        default {
            Write-Warn "Cancelled."
        }
    }
    exit 0
}

# ── List mode (default) ───────────────────────────────────────────────────
Write-Host "Session pool status:" -ForegroundColor White

$config = az containerapp sessionpool show `
    --name $SessionPoolName `
    --resource-group $ResourceGroup `
    --output json 2>$null | ConvertFrom-Json

$maxSessions = $config.properties.scaleConfiguration.maxConcurrentSessions
$readyInstances = $config.properties.scaleConfiguration.readySessionInstances
$cooldown = $config.properties.dynamicPoolConfiguration.lifecycleConfiguration.cooldownPeriodInSeconds

Write-Host ""
Write-Host "  Configuration" -ForegroundColor White
Write-Info "  Max sessions:     $maxSessions"
Write-Info "  Ready instances:  $readyInstances"
Write-Info "  Cooldown:         ${cooldown}s"
Write-Host ""
Write-Host "  Current state" -ForegroundColor White
Write-Info "  Ready pods:       $ready"
Write-Info "  Executing pods:   $executing"
Write-Info "  Creating pods:    $creating"

Write-Host ""
Write-Host "Commands:" -ForegroundColor Yellow
Write-Host "  Kill specific:    .\scripts\manage-sessions.ps1 -Kill -Identifier <id>"
Write-Host "  Kill all:         .\scripts\manage-sessions.ps1 -Kill"
Write-Host "  Reduce cooldown:  az containerapp sessionpool update --name $SessionPoolName --resource-group $ResourceGroup --cooldown-period 60"
Write-Host ""
