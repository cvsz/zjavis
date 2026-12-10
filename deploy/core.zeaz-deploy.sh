#!/usr/bin/env bash
#
# JARVIS Production Deployment for core.zeaz.dev
#
# Prerequisites (run once on the server):
#   1. DNS: core.zeaz.dev -> this server's public IP (A record)
#   2. Firewall: open ports 80, 443
#   3. Docker & Docker Compose installed
#   4. sudo access
#
# Usage:
#   cp .env.production.example .env
#   Edit .env with real values
#   sudo bash deploy/core.zeaz-deploy.sh
set -Eeuo pipefail

DOMAIN="core.zeaz.dev"
ADMIN_EMAIL="REPLACE_ME_ADMIN_EMAIL"
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${PROJECT_DIR}/.env"

echo "============================================================"
echo "JARVIS Production Deployment — ${DOMAIN}"
echo "============================================================"

# ------------------------------------------------------------------
# 1. Validate environment file
# ------------------------------------------------------------------
if [[ ! -f "${ENV_FILE}" ]]; then
  echo "ERROR: .env not found. Copy .env.production.example to .env and fill in REPLACE_ME values."
  exit 1
fi

# Check for placeholder values
if grep -q "REPLACE_ME" "${ENV_FILE}"; then
  echo "ERROR: .env still contains REPLACE_ME placeholders. Fill them in before deploying."
  grep "REPLACE_ME" "${ENV_FILE}" || true
  exit 1
fi

echo "[1/7] Environment file validated."

# ------------------------------------------------------------------
# 2. Install system dependencies
# ------------------------------------------------------------------
echo "[2/7] Installing system dependencies..."
if command -v apt-get >/dev/null 2>&1; then
  sudo apt-get update -y
  sudo apt-get install -y nginx certbot python3-certbot-nginx curl wget git
else
  echo "WARNING: apt-get not found. Install nginx, certbot manually."
fi

# ------------------------------------------------------------------
# 3. Configure nginx reverse proxy
# ------------------------------------------------------------------
echo "[3/7] Configuring nginx reverse proxy for ${DOMAIN}..."
sudo mkdir -p /etc/nginx/sites-available /etc/nginx/sites-enabled /var/www/certbot
sudo cp "${PROJECT_DIR}/deploy/nginx/core.zeaz.dev.conf" /etc/nginx/sites-available/jarvis
sudo ln -sf /etc/nginx/sites-available/jarvis /etc/nginx/sites-enabled/jarvis

# Remove default site if present
sudo rm -f /etc/nginx/sites-enabled/default

# Test nginx config
sudo nginx -t

echo "[4/7] Obtaining SSL certificate via Let's Encrypt..."
# Standalone mode (port 80 must be free)
sudo certbot certonly --standalone \
  --email "${ADMIN_EMAIL}" \
  --domain "${DOMAIN}" \
  --domain "www.${DOMAIN}" \
  --agree-tos \
  --no-eff-email \
  --non-interactive \
  --force-renewal || {
  echo "WARNING: Certbot failed. You may need to run certbot manually after DNS is configured."
  echo "  sudo certbot --nginx -d ${DOMAIN} -d www.${DOMAIN}"
}

# ------------------------------------------------------------------
# 4. Build and start JARVIS with Docker Compose
# ------------------------------------------------------------------
echo "[5/7] Building and starting JARVIS containers..."
cd "${PROJECT_DIR}"
docker compose -f docker-compose.prod.yml up -d --build

echo "[6/7] Waiting for JARVIS to be healthy..."
for i in $(seq 1 30); do
  if curl -sf http://127.0.0.1:8000/health >/dev/null 2>&1; then
    echo "JARVIS API is healthy."
    break
  fi
  echo "Waiting... (${i}/30)"
  sleep 5
done

# ------------------------------------------------------------------
# 5. Configure nginx to proxy to JARVIS
# ------------------------------------------------------------------
echo "[7/7] Reloading nginx..."
sudo systemctl reload nginx || sudo service nginx reload

echo ""
echo "============================================================"
echo "Deployment complete!"
echo "============================================================"
echo ""
echo "JARVIS is now running at:"
echo "  HTTPS: https://${DOMAIN}/health"
echo "  HTTP:  http://${DOMAIN}/health  (redirects to HTTPS)"
echo ""
echo "Next steps:"
echo "  1. Ensure DNS A record for ${DOMAIN} points to this server's public IP."
echo "  2. Ensure firewall allows ports 80 and 443."
echo "  3. Test: curl -I https://${DOMAIN}/health"
echo "  4. View logs: docker compose -f docker-compose.prod.yml logs -f"
echo "  5. Renew SSL: sudo certbot renew --dry-run"
echo ""
echo "Security reminders:"
echo "  - Never commit .env — it contains production secrets."
echo "  - Rotate JARVIS_APP_SECRET periodically."
echo "  - Keep Docker images and OS packages updated."
echo "============================================================"
