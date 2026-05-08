# ────────────────────────────────────────────────────────────────────────────
# teardown-aca.ps1 — Remove all Azure resources created by deploy-aca.ps1
#
# Usage:
#   .\scripts\teardown-aca.ps1
#   .\scripts\teardown-aca.ps1 -ResourceGroup "my-rg"
# ────────────────────────────────────────────────────────────────────────────

param(
    [string]$ResourceGroup = $(if ($env:ACA_RESOURCE_GROUP) { $env:ACA_RESOURCE_GROUP } else { "rg-copilot-studio" })
)

$ErrorActionPreference = "Stop"

Write-Host "This will DELETE the entire resource group: $ResourceGroup" -ForegroundColor Red
Write-Host "All resources inside it will be permanently removed." -ForegroundColor Red
$confirm = Read-Host "Type the resource group name to confirm"

if ($confirm -ne $ResourceGroup) {
    Write-Host "Aborted." -ForegroundColor Yellow
    exit 0
}

Write-Host "[INFO]  Deleting resource group: $ResourceGroup ..." -ForegroundColor Green
az group delete --name $ResourceGroup --yes --no-wait
Write-Host "[INFO]  Deletion initiated (runs in background). Check Azure portal for status." -ForegroundColor Green
