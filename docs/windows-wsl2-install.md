# JARVIS — Windows 11 + WSL2 Setup Guide

This guide walks you through installing, configuring, and running JARVIS
(PERSONAL AI Operating System) on **Windows 11** using **WSL2 Ubuntu 26.04**.

JARVIS runs inside WSL2 and binds to `0.0.0.0` so the API is reachable from
Windows 11 at `http://<wsl2-ip>:8000`.

---

## Prerequisites

### On Windows 11 (host)

| Requirement | Minimum | Recommended | Notes |
|-------------|---------|-------------|-------|
| Windows 11 | 22H2 | 23H2 / 24H2 | WSL2 available |
| WSL2 | Enabled | Enabled | `wsl --install` |
| Ubuntu 26.04 | WSL distro | WSL distro | Installed via `wsl --install -d Ubuntu-26.04` |
| Docker Desktop | 4.35+ | Latest | WSL2 backend enabled |
| RAM | 8 GB | 16 GB+ | JARVIS + PostgreSQL + Redis |
| Disk | 20 GB free | 50 GB+ | Docker images + database |
| CPU | 4 cores | 8 cores+ | Local inference is CPU-bound |

### Verify Windows prerequisites

Open **PowerShell as Administrator** and run:

```powershell
# Check WSL status
wsl --list --verbose

# Expected output:
#  NAME                   STATE           VERSION
#* Ubuntu-26.04           Running         2
```

If WSL is not installed:

```powershell
# Install WSL2 with Ubuntu 26.04 (requires reboot)
wsl --install -d Ubuntu-26.04
```

After reboot, launch **Ubuntu 26.04** from the Start menu and complete the
Linux username/password setup.

---

## Step 1 — Windows Host Setup (PowerShell)

Run the following in **PowerShell as Administrator** on Windows 11:

```powershell
# Enable WSL2 feature (if not already enabled)
dism.exe /online /enable-feature /featurename:Microsoft-Windows-Subsystem-Linux /all /norestart
dism.exe /online /enable-feature /featurename:VirtualMachinePlatform /all /norestart

# Set WSL2 as default
wsl --set-default-version 2

# Install Docker Desktop from https://desktop.docker.com/win/main/amd64/Docker%20Desktop%20Installer.exe
# Then in Docker Desktop Settings → Resources → WSL Integration → enable Ubuntu-26.04
```

Then run the Windows setup script:

```powershell
# Clone JARVIS (from Windows, so files are accessible to both systems)
git clone https://github.com/cvsz/zjavis.git
cd zjavis

# Run Windows host setup
.\scripts\setup-windows.ps1
```

This script:

- Verifies WSL2 is running
- Confirms Docker Desktop has WSL2 integration for Ubuntu-26.04
- Creates a Windows Defender firewall rule allowing inbound traffic on port 8000
- Prints your WSL2 IP address for accessing JARVIS from Windows

---

## Step 2 — WSL2 Ubuntu Setup (Linux)

Inside **Ubuntu 26.04** terminal:

```bash
# Clone JARVIS (if not already cloned from Windows)
git clone https://github.com/cvsz/zjavis.git
cd zjavis

# Make scripts executable and run WSL2 setup
chmod +x scripts/setup-wsl2.sh
./scripts/setup-wsl2.sh
```

This script:

- Updates apt and installs required packages (Python 3.14, PostgreSQL client, Docker CLI, etc.)
- Installs Python dependencies from `requirements.txt` and `requirements-dev.txt`
- Runs database migrations (`alembic upgrade head`)
- Runs the full quality gate (ruff, mypy, bandit, shellcheck, pytest, validate_repo)
- Builds the Docker image (`docker build -t jarvis:local`)
- Runs runtime validation (`GET /health` → HTTP 200)

---

## Step 3 — Configuration

Copy `.env.example` to `.env` and customize for your environment:

```bash
cp .env.example .env
```

Key settings for Windows 11 + WSL2:

| Variable | Recommended Value | Notes |
|----------|-------------------|-------|
| `JARVIS_APP_ENV` | `development` | Use `production` only with a real secret |
| `JARVIS_LOG_LEVEL` | `info` | `debug` for troubleshooting |
| `JARVIS_HOST` | `0.0.0.0` | **Required** — binds to all interfaces so Windows can reach WSL2 |
| `JARVIS_PORT` | `8000` | API port |
| `JARVIS_DATABASE_URL` | `postgresql+psycopg://jarvis:REPLACE_ME@localhost:5432/jarvis` | For local PostgreSQL |
| `JARVIS_APP_SECRET` | `<strong-random-secret>` | **Required** — fail-closed in production |
| `JARVIS_VOICE_ENABLED` | `false` | Requires audio hardware + STT/TTS credentials |
| `JARVIS_VISION_ENABLED` | `false` | Requires GPU + vision model credentials |

Generate a strong secret:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

> **Security warning:** Never commit `.env` with real secrets. `.env` is gitignored.
> `.env.example` contains only placeholders.

---

## Step 4 — Run JARVIS

### Option A: Direct (Python)

```bash
# Start PostgreSQL (WSL2 service)
sudo service postgresql start

# Run migrations
alembic upgrade head

# Start the API
PYTHONPATH=src python3 -m jarvis
```

### Option B: Docker Compose (recommended)

```bash
docker-compose up --build
```

This starts PostgreSQL, Redis, Ollama, and the JARVIS API together.
Ollama shares the Jarvis network namespace, and the gateway uses
`http://127.0.0.1:11434` with bounded local inference enabled by default.
Jarvis can start without Ollama; starting Ollama requires Jarvis's running
network namespace. If Jarvis is recreated, recreate its Ollama companion as
well. The API keeps its existing port 8000 publication. Ollama has no
host port publication by default, so Jarvis does not conflict with an
existing native Ollama even if the optional Compose companion is omitted.
To access the Compose companion directly from the host, explicitly use
`docker compose -f docker-compose.yml -f docker-compose.ollama-host.yml up --build`
and optionally set `JARVIS_OLLAMA_HOST_PORT` to an unused host port
(default 11434). This publishes on the host loopback only; the gateway
still uses container loopback port 11434. The Docker bridge and both containers
must be trusted: they share loopback sockets, and the Ollama listener is
reachable by peers on the project bridge. This is not a security boundary
between the two services or an outbound network firewall. For independent
Ollama lifecycle, use the direct local Python installation with a trusted
loopback Ollama server.

---

## Step 5 — Access from Windows 11

Find your WSL2 IP address:

```bash
# Inside Ubuntu
ip addr show eth0 | grep -oP '(?<=inet\s)\d+(\.\d+){3}'
```

Or from PowerShell:

```powershell
wsl --ipconfig
```

Then open in Windows:

```
http://<wsl2-ip>:8000/health
http://<wsl2-ip>:8000/ready
http://<wsl2-ip>:8000/metrics
http://<wsl2-ip>:8000/docs        (FastAPI interactive docs)
http://<wsl2-ip>:8000/dashboard    (JARVIS web UI — login required)
```

### Windows Defender Firewall

If the Windows host cannot reach the WSL2 IP, the Windows setup script
(`scripts/setup-windows.ps1`) creates an inbound firewall rule for port 8000.
Verify it exists:

```powershell
Get-NetFirewallRule -DisplayName "JARVIS API (WSL2)"
```

---

## Step 5b — Access WSL2 services from Windows (localhost forwarding)

WSL2 supports `localhost` port forwarding from Windows 11 build 22000+.
Once JARVIS is running inside WSL2, you can also access it from Windows at:

```
http://localhost:8000/health
```

This works because WSL2 forwards `localhost` ports to the distro. No extra
configuration is needed.

---

## Step 6 — Verify the Installation

Run the full validation suite from Ubuntu:

```bash
cd zjavis
make ci
```

Expected output:

```
==> Running full CI validation suite...
==> Validating repository structure, links, syntax, and security...
Repository structure, links, syntax, and security validation passed.
Validation passed
==> Linting Python files with ruff...
All checks passed!
==> Type-checking Python files with mypy...
Success: no issues found in 57 source files
==> Running unit tests...
425 passed, 0 failed
==> Compiling Python scripts...
All Python files compile successfully
==> Running security validation...
Repository structure, links, syntax, and security validation passed.
No tracked secret-bearing files found.
No potential secret-bearing files found.
==> All CI checks passed!
```

### Quick smoke test

```bash
# Health endpoint
curl -s http://localhost:8000/health | python3 -m json.tool

# Readiness endpoint (requires PostgreSQL)
curl -s http://localhost:8000/ready | python3 -m json.tool

# Metrics endpoint
curl -s http://localhost:8000/metrics | head -20
```

Expected `/health` response:

```json
{
  "service": "jarvis",
  "status": "alive"
}
```

---

## Step 7 — Run as a System Service (systemd, optional)

WSL2 supports `systemd` in Ubuntu 26.04. Enable it:

```bash
# Inside Ubuntu, edit /etc/wsl.conf (create if missing)
sudo tee /etc/wsl.conf > /dev/null <<'EOF'
[boot]
systemd=true
EOF

# Restart WSL from PowerShell
wsl --shutdown
# Then relaunch Ubuntu
```

Create a systemd service:

```bash
sudo tee /etc/systemd/system/jarvis.service > /dev/null <<'EOF'
[Unit]
Description=JARVIS API Server
After=network.target postgresql.service
Wants=postgresql.service

[Service]
Type=simple
WorkingDirectory=/home/<your-user>/zjavis
Environment=PYTHONPATH=/home/<your-user>/zjavis/src
Environment=JARVIS_DATABASE_URL=postgresql+psycopg://jarvis:REPLACE_ME@localhost:5432/jarvis
Environment=JARVIS_APP_SECRET=<your-secret>
ExecStart=/usr/bin/python3 -m jarvis
Restart=always
RestartSec=5
User=<your-user>

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now jarvis.service
sudo systemctl status jarvis.service
```

Replace `<your-user>` and `<your-secret>` with your actual values.

---

## Troubleshooting

| Problem | Solution |
|---------|----------|
| `wsl` command not found | Install WSL: `wsl --install` (requires reboot) |
| Docker Desktop WSL integration missing | Docker Desktop Settings → Resources → WSL Integration → enable Ubuntu-26.04 |
| `connection refused` on port 8000 | Ensure `JARVIS_HOST=0.0.0.0` in `.env` and the API is running |
| Windows can't reach WSL2 IP | Check Windows Defender firewall rule `JARVIS API (WSL2)` |
| `pg_isready` fails | Start PostgreSQL: `sudo service postgresql start` |
| `ModuleNotFoundError` | Run `pip install -r requirements.txt -r requirements-dev.txt` |
| Database authentication failed | Verify `JARVIS_DATABASE_URL` and PostgreSQL is running |
| `JARVIS_APP_SECRET` fail-closed error | Set a real secret in `.env` (required for production) |

---

## Uninstall / Cleanup

```bash
# Inside Ubuntu
docker-compose down -v
docker rmi jarvis:local

# From PowerShell (remove firewall rule)
Remove-NetFirewallRule -DisplayName "JARVIS API (WSL2)" -Confirm:$false

# Remove WSL distro (optional)
wsl --unregister Ubuntu-26.04
```

---

## Related Documents

| Document | Purpose |
|----------|---------|
| `README.md` | Project overview and feature list |
| `javis-blueprint.md` | Complete architecture blueprint |
| `ROADMAP.md` | Implementation status per phase |
| `SECURITY.md` | Security policy and controls |
| `AGENTS.md` | Repository agent contract |
| `docs/disaster-recovery.md` | Disaster recovery runbooks |
| `docs/backup-restore.md` | Backup and restore procedures |

---

*JARVIS — Personal AI Operating System. Local-first · Multimodal · Multi-agent · Secure · Observable · Production-oriented.*
