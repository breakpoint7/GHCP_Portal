#!/bin/bash
# ────────────────────────────────────────────────────────────────────────────
# deploy-aca.sh — Provision Azure Container Apps Dynamic Sessions environment
#                 for Copilot Studio
#
# Prerequisites:
#   - Azure CLI (az) installed and logged in
#   - Docker CLI (for building/pushing the session image)
#   - A GitHub OAuth App client ID (for user authentication)
#
# Usage:
#   chmod +x scripts/deploy-aca.sh
#   ./scripts/deploy-aca.sh
#
# The script will:
#   1. Create a resource group
#   2. Create an Azure Container Registry (ACR) and push the session image
#   3. Create a Container Apps Environment
#   4. Create a Dynamic Sessions pool with the custom session image
#   5. Deploy the Studio web app as a Container App
#   6. Output the .env values you need
# ────────────────────────────────────────────────────────────────────────────

set -euo pipefail

# ── Configuration — edit these or pass as env vars ──────────────────────────
SUBSCRIPTION_ID="${ACA_SUBSCRIPTION_ID:-}"
RESOURCE_GROUP="${ACA_RESOURCE_GROUP:-rg-copilot-studio}"
LOCATION="${ACA_LOCATION:-eastus}"
ACR_NAME="${ACA_ACR_NAME:-crcopilotstudio}"
ENVIRONMENT_NAME="${ACA_ENVIRONMENT_NAME:-cae-copilot-studio}"
SESSION_POOL_NAME="${ACA_SESSION_POOL_NAME:-pool-copilot-sessions}"
STUDIO_APP_NAME="${ACA_STUDIO_APP_NAME:-ca-copilot-studio}"
APP_INSIGHTS_NAME="${ACA_APP_INSIGHTS_NAME:-ai-copilot-studio}"
SESSION_IMAGE_NAME="ghcp-session-agent"
SESSION_IMAGE_TAG="latest"
GITHUB_OAUTH_CLIENT_ID="${GITHUB_OAUTH_CLIENT_ID:-}"

# ── Colors ──────────────────────────────────────────────────────────────────
RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; NC='\033[0m'
info()  { echo -e "${GREEN}[INFO]${NC}  $*"; }
warn()  { echo -e "${YELLOW}[WARN]${NC}  $*"; }
error() { echo -e "${RED}[ERROR]${NC} $*"; exit 1; }

# ── Pre-flight checks ──────────────────────────────────────────────────────
command -v az >/dev/null 2>&1    || error "Azure CLI (az) not found. Install: https://aka.ms/install-azure-cli"
command -v docker >/dev/null 2>&1 || error "Docker CLI not found."

if [ -z "$SUBSCRIPTION_ID" ]; then
    SUBSCRIPTION_ID=$(az account show --query id -o tsv 2>/dev/null || true)
    if [ -z "$SUBSCRIPTION_ID" ]; then
        error "No Azure subscription found. Run 'az login' first or set ACA_SUBSCRIPTION_ID."
    fi
    info "Using subscription: $SUBSCRIPTION_ID"
fi

az account set --subscription "$SUBSCRIPTION_ID"

# ── 1. Resource Group ──────────────────────────────────────────────────────
info "Creating resource group: $RESOURCE_GROUP in $LOCATION"
az group create \
    --name "$RESOURCE_GROUP" \
    --location "$LOCATION" \
    --output none

# ── 2. Azure Container Registry ───────────────────────────────────────────
info "Creating Azure Container Registry: $ACR_NAME"
az acr create \
    --resource-group "$RESOURCE_GROUP" \
    --name "$ACR_NAME" \
    --sku Basic \
    --admin-enabled true \
    --output none

ACR_LOGIN_SERVER=$(az acr show --name "$ACR_NAME" --query loginServer -o tsv)
info "ACR login server: $ACR_LOGIN_SERVER"

# Log in to ACR
info "Logging in to ACR..."
az acr login --name "$ACR_NAME"

# Build and push the session agent image
FULL_IMAGE="${ACR_LOGIN_SERVER}/${SESSION_IMAGE_NAME}:${SESSION_IMAGE_TAG}"
info "Building and pushing session image: $FULL_IMAGE"
docker build -t "$FULL_IMAGE" ./container
docker push "$FULL_IMAGE"

# ── 3. Container Apps Environment ─────────────────────────────────────────
info "Creating Container Apps Environment: $ENVIRONMENT_NAME"
az containerapp env create \
    --name "$ENVIRONMENT_NAME" \
    --resource-group "$RESOURCE_GROUP" \
    --location "$LOCATION" \
    --output none

# ── 4. Dynamic Sessions Pool ─────────────────────────────────────────────
info "Creating Dynamic Sessions pool: $SESSION_POOL_NAME"

# Get ACR credentials for the session pool
ACR_USERNAME=$(az acr credential show --name "$ACR_NAME" --query username -o tsv)
ACR_PASSWORD=$(az acr credential show --name "$ACR_NAME" --query "passwords[0].value" -o tsv)

az containerapp sessionpool create \
    --name "$SESSION_POOL_NAME" \
    --resource-group "$RESOURCE_GROUP" \
    --environment "$ENVIRONMENT_NAME" \
    --location "$LOCATION" \
    --container-type "CustomContainer" \
    --image "$FULL_IMAGE" \
    --registry-server "$ACR_LOGIN_SERVER" \
    --registry-username "$ACR_USERNAME" \
    --registry-password "$ACR_PASSWORD" \
    --cpu 1.0 \
    --memory 2.0Gi \
    --max-sessions 50 \
    --cooldown-period 600 \
    --target-port 8080 \
    --output none

# Get the session pool management endpoint
SESSION_POOL_ENDPOINT=$(az containerapp sessionpool show \
    --name "$SESSION_POOL_NAME" \
    --resource-group "$RESOURCE_GROUP" \
    --query "properties.poolManagementEndpoint" -o tsv)

info "Session pool endpoint: $SESSION_POOL_ENDPOINT"

# ── 4b. Application Insights (workspace-based) ───────────────────────
info "Ensuring Application Insights resource: $APP_INSIGHTS_NAME"
az extension add --name application-insights --only-show-errors --output none 2>/dev/null || true

# Find the Log Analytics workspace that the ACA environment was wired to
ENV_WS_CUSTOMER_ID=$(az containerapp env show \
    --name "$ENVIRONMENT_NAME" --resource-group "$RESOURCE_GROUP" \
    --query "properties.appLogsConfiguration.logAnalyticsConfiguration.customerId" -o tsv 2>/dev/null || true)

WORKSPACE_ID=""
if [ -n "$ENV_WS_CUSTOMER_ID" ]; then
    WORKSPACE_ID=$(az monitor log-analytics workspace list \
        --resource-group "$RESOURCE_GROUP" \
        --query "[?customerId=='${ENV_WS_CUSTOMER_ID}'].id | [0]" -o tsv 2>/dev/null || true)
fi
if [ -z "$WORKSPACE_ID" ]; then
    WORKSPACE_ID=$(az monitor log-analytics workspace list \
        --resource-group "$RESOURCE_GROUP" --query "[0].id" -o tsv 2>/dev/null || true)
fi

if az monitor app-insights component show --app "$APP_INSIGHTS_NAME" --resource-group "$RESOURCE_GROUP" --query name -o tsv >/dev/null 2>&1; then
    info "Application Insights '$APP_INSIGHTS_NAME' already exists - skipping creation."
else
    if [ -n "$WORKSPACE_ID" ]; then
        info "Creating workspace-based Application Insights backed by: $(basename $WORKSPACE_ID)"
        az monitor app-insights component create \
            --app "$APP_INSIGHTS_NAME" \
            --resource-group "$RESOURCE_GROUP" \
            --location "$LOCATION" \
            --workspace "$WORKSPACE_ID" \
            --output none
    else
        warn "No Log Analytics workspace found in '$RESOURCE_GROUP'; creating classic Application Insights."
        az monitor app-insights component create \
            --app "$APP_INSIGHTS_NAME" \
            --resource-group "$RESOURCE_GROUP" \
            --location "$LOCATION" \
            --output none
    fi
fi

APP_INSIGHTS_CONNECTION_STRING=$(az monitor app-insights component show \
    --app "$APP_INSIGHTS_NAME" --resource-group "$RESOURCE_GROUP" \
    --query connectionString -o tsv)
if [ -z "$APP_INSIGHTS_CONNECTION_STRING" ]; then
    warn "Application Insights connection string not available; Studio will start without telemetry export."
fi

# ── 5. Studio Web App (Container App) ────────────────────────────────────
info "Building and pushing Studio image..."
STUDIO_IMAGE="${ACR_LOGIN_SERVER}/copilot-studio:latest"
docker build -t "$STUDIO_IMAGE" -f Dockerfile.studio .
docker push "$STUDIO_IMAGE"

info "Creating Studio Container App: $STUDIO_APP_NAME"
az containerapp create \
    --name "$STUDIO_APP_NAME" \
    --resource-group "$RESOURCE_GROUP" \
    --environment "$ENVIRONMENT_NAME" \
    --image "$STUDIO_IMAGE" \
    --registry-server "$ACR_LOGIN_SERVER" \
    --registry-username "$ACR_USERNAME" \
    --registry-password "$ACR_PASSWORD" \
    --target-port 8000 \
    --ingress external \
    --min-replicas 1 \
    --max-replicas 3 \
    --cpu 0.5 \
    --memory 1.0Gi \
    --env-vars \
        "CONTAINER_PROVIDER=aca" \
        "ACA_ENDPOINT=${SESSION_POOL_ENDPOINT}" \
        "ACA_RESOURCE_GROUP=${RESOURCE_GROUP}" \
        "ACA_SESSION_POOL_NAME=${SESSION_POOL_NAME}" \
        "ACA_SUBSCRIPTION_ID=${SUBSCRIPTION_ID}" \
        "GITHUB_OAUTH_CLIENT_ID=${GITHUB_OAUTH_CLIENT_ID}" \
        "APPLICATIONINSIGHTS_CONNECTION_STRING=${APP_INSIGHTS_CONNECTION_STRING}" \
        "LOG_LEVEL=INFO" \
    --output none

# Get the Studio FQDN
STUDIO_FQDN=$(az containerapp show \
    --name "$STUDIO_APP_NAME" \
    --resource-group "$RESOURCE_GROUP" \
    --query "properties.configuration.ingress.fqdn" -o tsv)

# ── 6. Enable Managed Identity ──────────────────────────────────────────
info "Enabling system-assigned managed identity on Studio app..."
IDENTITY_PRINCIPAL=$(az containerapp identity assign \
    --name "$STUDIO_APP_NAME" \
    --resource-group "$RESOURCE_GROUP" \
    --system-assigned \
    --query principalId -o tsv)

# Grant the Studio app access to the session pool
info "Granting Studio managed identity access to session pool..."
SESSION_POOL_ID=$(az containerapp sessionpool show \
    --name "$SESSION_POOL_NAME" \
    --resource-group "$RESOURCE_GROUP" \
    --query id -o tsv)

az role assignment create \
    --role "Azure ContainerApps Session Executor" \
    --assignee "$IDENTITY_PRINCIPAL" \
    --scope "$SESSION_POOL_ID" \
    --output none 2>/dev/null || \
az role assignment create \
    --role "Contributor" \
    --assignee "$IDENTITY_PRINCIPAL" \
    --scope "$SESSION_POOL_ID" \
    --output none

# ── Done ─────────────────────────────────────────────────────────────────
echo ""
echo "════════════════════════════════════════════════════════════════"
echo -e "${GREEN}Deployment complete!${NC}"
echo "════════════════════════════════════════════════════════════════"
echo ""
echo "Studio URL:        https://${STUDIO_FQDN}"
echo "Session Pool:      ${SESSION_POOL_NAME}"
echo "Pool Endpoint:     ${SESSION_POOL_ENDPOINT}"
echo "App Insights:      ${APP_INSIGHTS_NAME}"
echo ""
echo "── .env values for local development with ACA ──────────────"
echo ""
echo "CONTAINER_PROVIDER=aca"
echo "ACA_SUBSCRIPTION_ID=${SUBSCRIPTION_ID}"
echo "ACA_RESOURCE_GROUP=${RESOURCE_GROUP}"
echo "ACA_SESSION_POOL_NAME=${SESSION_POOL_NAME}"
echo "ACA_ENDPOINT=${SESSION_POOL_ENDPOINT}"
echo ""
echo "── Next steps ──────────────────────────────────────────────"
echo "1. Update your GitHub OAuth App callback URL to:"
echo "   https://${STUDIO_FQDN}"
echo "2. Set GITHUB_OAUTH_CLIENT_ID on the Container App if not set:"
echo "   az containerapp update --name $STUDIO_APP_NAME \\"
echo "     --resource-group $RESOURCE_GROUP \\"
echo "     --set-env-vars GITHUB_OAUTH_CLIENT_ID=<your-client-id>"
echo ""
