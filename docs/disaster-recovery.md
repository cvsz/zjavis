# Disaster Recovery Runbook — JARVIS

This document provides executable disaster recovery runbooks for JARVIS
operators. It covers detection, containment, recovery, and validation for
the scenarios identified in docs/backup-restore.md.

Per blueprint §18, a backup is not proven usable until a restore test has
completed successfully and the restored data has been validated. The
restore drill is automated via `scripts/drill_restore.py`.

## Prerequisites

- PostgreSQL 16+ (source and target)
- `pg_dump`, `pg_restore` client tools
- Python 3.12+ with `PYTHONPATH=src` set
- `JARVIS_DATABASE_URL` environment variable
- `age` encryption tool (for encrypted backups)

## Scenario 1 — Database Unavailable

### Detection
`GET /ready` returns HTTP 503 (fail-closed when DB unavailable).

### Containment
- Stop accepting mutations: the API already fails closed for writes.
- Alert on-call via Prometheus rule `JarvisApiServerErrors` or
  `JarvisAuthFailuresHigh`.

### Recovery
```bash
# 1. Verify the primary database is down
pg_isready -h "$PGHOST" -p "$PGPORT"

# 2. Restore from latest backup to a fresh PostgreSQL instance
JARVIS_DATABASE_URL="postgresql+psycopg://jarvis:REPLACE_ME@drill-host:5432/jarvis" \
  python3 scripts/drill_restore.py

# 3. Point the application at the restored database
#    (update JARVIS_DATABASE_URL and restart the API)
PYTHONPATH=src python3 -m uvicorn jarvis.api.main:create_app --factory
```

### Validation
```bash
curl -f http://localhost:8000/ready
# Expect: HTTP 200
```

## Scenario 2 — Database Corruption

### Detection
- Checksum failures in PostgreSQL logs
- `pg_restore --list` fails on backup
- Application errors on queries that previously worked

### Containment
- Stop all writes immediately
- Isolate the corrupted instance from the network

### Recovery
```bash
# 1. Provision a fresh PostgreSQL 16 instance
docker run --name jarvis-dr-pg \
  -e POSTGRES_USER=jarvis -e POSTGRES_PASSWORD="<db_password>" \
  -e POSTGRES_DB=jarvis -p 5432:5432 -d postgres:16-alpine

# 2. Restore from the last known-good backup
JARVIS_DATABASE_URL="postgresql+psycopg://jarvis:REPLACE_ME@localhost:5432/jarvis" \
  python3 scripts/restore_db.py \
  --backup /backups/jarvis-db-YYYYMMDD-HHMMSS.dump

# 3. Run Alembic migrations to head
JARVIS_DATABASE_URL="postgresql+psycopg://jarvis:REPLACE_ME@localhost:5432/jarvis" \
  alembic upgrade head
```

### Validation
```bash
# Verify all 14 core tables exist and are non-empty
PYTHONPATH=src python3 scripts/restore_db.py --validate-only

# Hit the readiness probe
curl -f http://localhost:8000/ready
```

## Scenario 3 — Backup Failure

### Detection
- Prometheus alert or cron job failure notification
- `scripts/backup_db.py` returns non-zero exit code
- `pg_restore --list` verification fails

### Containment
- Investigate storage destination (disk full, credentials, network)
- Rotate backup credentials if compromised

### Recovery
```bash
# 1. Check available disk space
df -h /backups

# 2. Retry backup with verbose output
JARVIS_DATABASE_URL="postgresql+psycopg://jarvis:REPLACE_ME@localhost:5432/jarvis" \
  python3 scripts/backup_db.py --output /backups/jarvis-db-retry.dump

# 3. Verify the retry backup
pg_restore --list /backups/jarvis-db-retry.dump > /dev/null
```

### Validation
```bash
# Backup completes successfully and verifies
echo $?
# Expect: 0
```

## Scenario 4 — Secret Compromise

### Detection
- Audit event alert for unauthorized access
- Secret scan finding (e.g., committed credential)
- Reports of exposed `JARVIS_APP_SECRET` or provider API keys

### Containment
- Revoke all active sessions immediately
- Rotate the compromised credential

### Recovery
```bash
# 1. Rotate JARVIS_APP_SECRET (invalidates all existing JWTs)
export JARVIS_APP_SECRET="<new-secure-random-value>"

# 2. Rotate any exposed provider API keys via the provider console
#    (OpenAI, NVIDIA NIM, Azure Speech, etc.)

# 3. Restart the API to pick up the new secret
#    All existing sessions are invalidated; users must re-authenticate
```

### Validation
```bash
# Verify no unauthorized access after rotation
curl -H "Authorization: Bearer <old-token>" http://localhost:8000/me
# Expect: HTTP 401 Unauthorized
```

## Scenario 5 — Complete Site Loss

### Detection
- Ingress timeout / load balancer reports all targets unhealthy
- DNS resolution fails for the JARVIS API hostname

### Containment
- Activate the disaster recovery site
- Update DNS to point to the DR site

### Recovery
```bash
# 1. Restore from off-site backup at the DR site
JARVIS_DATABASE_URL="REPLACE_ME_DR_DB_URL" \
  python3 scripts/drill_restore.py

# 2. Build and deploy the JARVIS container image at the DR site
# Build locally (ghcr.io/cvsz/zjavis:latest is not auto-published; build
# from source with `docker build -t jarvis:local .` and tag/push to your
# registry before deploying to the DR site).
docker build -t jarvis:dr-site .
docker run -d --name jarvis-dr \
  -e JARVIS_DATABASE_URL="REPLACE_ME_DR_DB_URL" \
  -e JARVIS_APP_SECRET="REPLACE_ME_DR_APP_SECRET" \
  -p 8000:8000 \
  jarvis:dr-site

# 3. Update DNS / ingress to point to the DR site
```

### Validation
```bash
# End-to-end user journey at the DR site
curl -f https://dr-site.example.com/health
# Expect: HTTP 200
```

## Recovery Objectives

| Objective | Target | Measured |
|-----------|--------|----------|
| RPO (Recovery Point Objective) | 24 hours | Daily automated backup |
| RTO (Recovery Time Objective) | 4 hours | Includes restore + validation |
| Backup retention | 30 days | Rotated automatically |
| Backup encryption | age-256 at rest | Encrypted before off-site copy |
| Restore drill frequency | Quarterly | Automated via scripts/drill_restore.py |

These are **design targets**. The restore drill has been automated but
must be executed against a live PostgreSQL instance to produce measured
evidence (see Final-Report.md).

## Related Documents

- `docs/backup-restore.md` — Backup and restore procedures
- `scripts/backup_db.py` — Compressed custom-format `pg_dump` with optional age encryption
- `scripts/restore_db.py` — `pg_restore` with Alembic migration and row-count validation
- `scripts/drill_restore.py` — Orchestrates seed → backup → restore → validate
- `scripts/seed_drill_data.py` — Idempotent minimal data across all 14 core entities
- `javis-blueprint.md` §18 — Backup, Recovery, and Data Lifecycle
- `ROADMAP.md` Phase 11 — Production Hardening
