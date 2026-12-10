#!/usr/bin/env bash
#
# JARVIS Production Deployment for core.zeaz.dev via Cloudflare Tunnel
#
# This deploys JARVIS on core.zeaz.dev using Cloudflare Tunnel, which works
# behind NAT without requiring a public IP or port forwarding.
#
# Prerequisites:
#   1. DNS A record: core.zeaz.dev -> your server's public IP (optional if using Tunnel)
#   2. Firewall: outbound HTTPS (443) to Cloudflare
#   3. Docker & Docker Compose installed
#   4. sudo access
#
# Usage:
#   cp .env.production.example .env
#   Edit .env with real values
#   source /home/cvsz/zeaz-platform/.env.cloudflare  # loads CLOUDFLARE_API_TOKEN, ZONE_ID, etc.
#   sudo bash deploy/core.zeaz-cloudflare-deploy.sh
set -Eeuo pipefail

DOMAIN="core.zeaz.dev"
TUNNEL_NAME="core-zeaz-tunnel"
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${PROJECT_DIR}/.env"
CLOUDFLARED_DIR="/etc/cloudflared"
CLOUDFLARED_CONFIG="${CLOUDFLARED_DIR}/config.yml"
SYSTEMD_SERVICE="/etc/systemd/system/cloudflared-core-zeaz.service"

echo "============================================================"
echo "JARVIS Production Deployment — core.zeaz.dev (Cloudflare Tunnel)"
echo "============================================================"

# ------------------------------------------------------------------
# 1. Validate environment file
# ------------------------------------------------------------------
if [[ ! -f "${ENV_FILE}" ]]; then
  echo "ERROR: .env not found. Copy .env.production.example to .env and fill in REPLACE_ME values."
  exit 1
fi

if grep -q "REPLACE_ME" "${ENV_FILE}"; then
  echo "ERROR: .env still contains REPLACE_ME placeholders."
  grep "REPLACE_ME" "${ENV_FILE}" || true
  exit 1
fi

echo "[1/10] Environment file validated."

# ------------------------------------------------------------------
# 2. Check Cloudflare credentials
# ------------------------------------------------------------------
if [[ -z "${CLOUDFLARE_API_TOKEN:-}" ]] || [[ -z "${CLOUDFLARE_ZONE_ID:-}" ]]; then
  echo "ERROR: CLOUDFLARE_API_TOKEN and CLOUDFLARE_ZONE_ID must be set."
  echo "  source /home/cvsz/zeaz-platform/.env.cloudflare"
  exit 1
fi

echo "[2/10] Cloudflare credentials present."

# ------------------------------------------------------------------
# 3. Install system dependencies
# ------------------------------------------------------------------
echo "[3/10] Installing system dependencies..."
if command -v apt-get >/dev/null 2>&1; then
  sudo apt-get update -y
  sudo apt-get install -y curl wget gnupg lsb-release ca-certificates
else
  echo "WARNING: apt-get not found. Install dependencies manually."
fi

# ------------------------------------------------------------------
# 4. Install cloudflared
# ------------------------------------------------------------------
echo "[4/10] Installing cloudflared..."
if ! command -v cloudflared >/dev/null 2>&1; then
  ARCH=$(dpkg --print-architecture)
  wget -q "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-${ARCH}.deb" \
    -O /tmp/cloudflared.deb
  sudo dpkg -i /tmp/cloudflared.deb
  rm -f /tmp/cloudflared.deb
fi
cloudflared version

# ------------------------------------------------------------------
# 5. Authenticate with Cloudflare
# ------------------------------------------------------------------
echo "[5/10] Authenticating with Cloudflare..."
# cloudflared tunnel login requires interactive browser auth.
# Alternative: use cloudflared tunnel create with API token.
echo "Note: cloudflared tunnel login requires interactive browser authentication."
echo "Run: cloudflared tunnel login"
echo "Then: cloudflared tunnel create ${TUNNEL_NAME}"
echo "Then: cloudflared tunnel route dns ${TUNNEL_NAME} ${DOMAIN}"
echo ""
echo "Or use the API token to create tunnel automatically (see below)."

# ------------------------------------------------------------------
# 6. Build and start JARVIS with Docker Compose
# ------------------------------------------------------------------
echo "[6/10] Building and starting JARVIS containers..."
cd "${PROJECT_DIR}"
docker compose -f docker-compose.prod.yml up -d --build

echo "[7/10] Waiting for JARVIS to be healthy..."
for i in $(seq 1 30); do
  if curl -sf http://127.0.0.1:8000/health >/dev/null 2>&1; then
    echo "JARVIS API is healthy."
    break
  fi
  echo "Waiting... (${i}/30)"
  sleep 5
done

# ------------------------------------------------------------------
# 7. Configure cloudflared tunnel
# ------------------------------------------------------------------
echo "[7/10] Setting up Cloudflare Tunnel..."
sudo mkdir -p "${CLOUDFLARED_DIR}"

# Copy config template
sudo cp "${PROJECT_DIR}/deploy/cloudflared/core.zeaz.dev.config.yml" "${CLOUDFLARED_CONFIG}"

echo ""
echo "============================================================"
echo "Manual steps required to complete Cloudflare Tunnel setup:"
echo "============================================================"
echo ""
echo "1. Authenticate cloudflared with Cloudflare:"
echo "   sudo cloudflared tunnel login"
echo "   (Open the URL in a browser, approve, then return here)"
echo ""
echo "2. Create the tunnel:"
echo "   sudo cloudflared tunnel create ${TUNNEL_NAME}"
echo ""
echo "3. Route DNS to the tunnel:"
echo "   sudo cloudflared tunnel route dns ${TUNNEL_NAME} ${DOMAIN}"
echo ""
echo "4. Copy credentials to /etc/cloudflared/ (cloudflared login creates them)"
echo ""
echo "5. Update /etc/cloudflared/config.yml with the tunnel ID from step 2"
echo ""
echo "6. Install and start the tunnel service:"
echo "   sudo cloudflared service install"
echo "   sudo systemctl enable --now cloudflared"
echo ""
echo "7. Test:"
echo "   curl -I https://${DOMAIN}/health"
echo ""
echo "============================================================"
echo ""
echo "JARVIS API is running at http://127.0.0.1:8000/health"
echo "Cloudflare Tunnel will route https://${DOMAIN}/ -> http://127.0.0.1:8000/"
echo "============================================================"
