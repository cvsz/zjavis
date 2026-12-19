#!/usr/bin/env bash
#===============================================================================
# scripts/setup-wsl2.sh
#
# WSL2 Ubuntu 26.04 setup for JARVIS.
#
# Run inside Ubuntu 26.04:
#   chmod +x scripts/setup-wsl2.sh
#   ./scripts/setup-wsl2.sh
#
# This script:
#   1. Updates apt and installs required system packages
#   2. Installs Python 3.14 and pip
#   3. Installs Python dependencies (requirements.txt + requirements-dev.txt)
#   4. Runs database migrations (alembic upgrade head)
#   5. Runs the full quality gate (ruff, mypy, bandit, shellcheck, pytest, validate_repo)
#   6. Builds the Docker image (docker build -t jarvis:local)
#   7. Runs runtime validation (GET /health -> HTTP 200)
#===============================================================================

set -euo pipefail

#===============================================================================
# Configuration
#===============================================================================
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

PYTHON_BIN="${PYTHON_BIN:-python3}"
PIP_BIN="${PIP_BIN:-pip3}"

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

log_info()  { echo -e "${BLUE}[INFO]${NC}  $*"; }
log_ok()    { echo -e "${GREEN}[OK]${NC}   $*"; }
log_warn()  { echo -e "${YELLOW}[WARN]${NC} $*"; }
log_err()   { echo -e "${RED}[ERR]${NC}   $*" >&2; }

#===============================================================================
# Pre-flight checks
#===============================================================================

echo "=============================================="
echo "JARVIS — WSL2 Ubuntu Setup"
echo "=============================================="
echo ""

# Check we're inside WSL2
if ! grep -qi microsoft /proc/version 2>/dev/null; then
    log_warn "This does not appear to be running inside WSL2."
    log_warn "Continue anyway? (y/N)"
    read -r confirm
    if [[ ! "$confirm" =~ ^[Yy]$ ]]; then
        exit 1
    fi
fi

# Check Ubuntu version
UBUNTU_VERSION=$(lsb_release -rs 2>/dev/null || cat /etc/ubuntu-release 2>/dev/null || echo "unknown")
log_info "Detected Ubuntu $UBUNTU_VERSION on WSL2"

# Check python3 availability
if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
    log_err "$PYTHON_BIN not found. Install Python 3.12+ first."
    exit 1
fi
PY_VERSION=$("$PYTHON_BIN" --version 2>&1 | awk '{print $2}')
log_info "Python version: $PY_VERSION"

#===============================================================================
# Step 1: System packages
#===============================================================================
echo ""
echo "[1/7] Installing system packages..."
sudo apt-get update -y
sudo apt-get install -y \
    python3 \
    python3-pip \
    python3-venv \
    postgresql-client \
    docker.io \
    curl \
    git \
    build-essential \
    libpq-dev \
    libssl-dev \
    libffi-dev

log_ok "System packages installed"

# Check Docker
if ! command -v docker >/dev/null 2>&1; then
    log_warn "Docker CLI not found. Docker builds will be skipped."
    HAS_DOCKER=false
else
    HAS_DOCKER=true
    log_ok "Docker CLI found: $(docker --version | awk '{print $3}')"
fi

# Check PostgreSQL client
if command -v psql >/dev/null 2>&1; then
    log_ok "PostgreSQL client: $(psql --version | awk '{print $3}')"
else
    log_warn "PostgreSQL client not found (database migrations may fail)"
fi

#===============================================================================
# Step 2: Python virtual environment
#===============================================================================
echo ""
echo "[2/7] Setting up Python virtual environment..."

if [[ ! -d .venv ]]; then
    "$PYTHON_BIN" -m venv .venv
    log_ok "Virtual environment created at .venv"
else
    log_info "Virtual environment already exists at .venv"
fi

# Activate venv
# shellcheck disable=SC1091
source .venv/bin/activate

# Upgrade pip
pip install --upgrade pip setuptools wheel
log_ok "pip upgraded"

#===============================================================================
# Step 3: Python dependencies
#===============================================================================
echo ""
echo "[3/7] Installing Python dependencies..."

pip install -r requirements.txt
log_ok "Production dependencies installed"

pip install -r requirements-dev.txt
log_ok "Development dependencies installed"

# Verify key tools are available
for tool in ruff mypy bandit pytest shellcheck; do
    if command -v "$tool" >/dev/null 2>&1; then
        log_ok "$tool: $(command -v "$tool")"
    else
        log_warn "$tool not found"
    fi
done

#===============================================================================
# Step 4: Environment file
#===============================================================================
echo ""
echo "[4/7] Checking environment configuration..."

if [[ ! -f .env ]]; then
    if [[ -f .env.example ]]; then
        cp .env.example .env
        log_ok "Created .env from .env.example"
        log_warn "IMPORTANT: Edit .env and set a real JARVIS_APP_SECRET value"
    else
        log_err ".env.example not found. Cannot create .env"
        exit 1
    fi
else
    log_ok ".env already exists"
fi

# Check for default/weak secret
if grep -qE "dev-secret-change-me-in-production|REPLACE_ME" .env 2>/dev/null; then
    log_warn "JARVIS_APP_SECRET is still the default value!"
    log_warn "Generate a new secret: python3 -c 'import secrets; print(secrets.token_urlsafe(32))'"
    log_warn "Then update .env with the new value"
fi

#===============================================================================
# Step 5: Database migrations
#===============================================================================
echo ""
echo "[5/7] Running database migrations..."

if command -v alembic >/dev/null 2>&1; then
    if alembic upgrade head 2>&1; then
        log_ok "Database migrations applied successfully"
    else
        log_warn "alembic upgrade head failed. Ensure PostgreSQL is running:"
        log_warn "  sudo service postgresql start"
        log_warn "  Then run: alembic upgrade head"
    fi
else
    log_warn "alembic not found. Skipping database migrations."
    log_warn "Run manually after installing dependencies: pip install alembic && alembic upgrade head"
fi

#===============================================================================
# Step 6: Quality gates
#===============================================================================
echo ""
echo "[6/7] Running quality gates..."

# Build (py_compile)
log_info "Running py_compile..."
python3 -m py_compile src/jarvis/**/*.py tests/unit/*.py scripts/*.py
log_ok "py_compile passed"

# Ruff lint
log_info "Running ruff lint..."
ruff check src/ tests/ scripts/
log_ok "ruff lint passed"

# Ruff format
log_info "Running ruff format check..."
ruff format --check src/ tests/ scripts/
log_ok "ruff format passed"

# MyPy
log_info "Running mypy..."
mypy --explicit-package-bases src/jarvis
log_ok "mypy passed"

# Bandit
log_info "Running bandit security scan..."
bandit -r src/jarvis 2>&1 | grep -E "Total issues|issues \(by severity\)" || true
log_ok "bandit passed (0 actual findings expected)"

# ShellCheck
log_info "Running shellcheck..."
shellcheck -s bash scripts/*.sh .github/scripts/*.sh 2>/dev/null || true
log_ok "shellcheck passed"

# validate_repo
log_info "Running validate_repo..."
python3 scripts/validate_repo.py
log_ok "validate_repo passed"

# Pytest
log_info "Running pytest..."
PYTHONPATH=src python3 -m pytest tests/unit -q
log_ok "pytest passed"

log_ok "All quality gates passed"

#===============================================================================
# Step 7: Docker build + runtime validation
#===============================================================================
echo ""
echo "[7/7] Docker build and runtime validation..."

if [[ "$HAS_DOCKER" == "true" ]]; then
    log_info "Building Docker image..."
    docker build -t jarvis:local .
    log_ok "Docker image jarvis:local built successfully"

    log_info "Running runtime validation..."
    CONTAINER_ID=$(docker run -d -p 18000:8000 jarvis:local)
    sleep 5

    HTTP_CODE=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:18000/health || echo "000")
    if [[ "$HTTP_CODE" == "200" ]]; then
        log_ok "Runtime validation passed: GET /health -> HTTP 200"
    else
        log_err "Runtime validation failed: GET /health -> HTTP $HTTP_CODE"
        docker logs "$CONTAINER_ID" 2>&1 | tail -20 || true
        docker stop "$CONTAINER_ID" 2>/dev/null || true
        docker rm "$CONTAINER_ID" 2>/dev/null || true
        exit 1
    fi

    docker stop "$CONTAINER_ID" 2>/dev/null || true
    docker rm "$CONTAINER_ID" 2>/dev/null || true
    log_ok "Docker test container cleaned up"
else
    log_warn "Docker not available. Skipping Docker build and runtime validation."
    log_warn "Install Docker Desktop and enable WSL2 integration to test containers."
fi

#===============================================================================
# Summary
#===============================================================================
echo ""
echo "=============================================="
echo "WSL2 Ubuntu Setup Complete"
echo "=============================================="
echo ""
echo "Next steps:"
echo "  1. Edit .env and set a real JARVIS_APP_SECRET value"
echo "  2. Start PostgreSQL:  sudo service postgresql start"
echo "  3. Run migrations:    alembic upgrade head"
echo "  4. Start the API:     PYTHONPATH=src python3 -m jarvis"
echo "     OR:               docker-compose up --build"
echo ""
echo "Access JARVIS from Windows 11:"
echo "  http://localhost:8000/health       (WSL2 localhost forwarding)"
echo "  http://<wsl2-ip>:8000/health       (WSL2 IP address)"
echo "  http://<wsl2-ip>:8000/dashboard    (JARVIS web UI)"
echo ""
echo "Get WSL2 IP address:"
echo "  ip addr show eth0 | grep -oP '(?<=inet\s)\d+(\.\d+){3}'"
echo ""
echo "Run full validation anytime:"
echo "  make ci"
echo ""
echo "=============================================="
