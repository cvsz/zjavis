# Compose production core qualification

The production file is a **core-stack candidate**, not authorization to deploy.
The default stack runs PostgreSQL 18, Redis, one migration job, and the API.
The API is exposed only on loopback; PostgreSQL and Redis remain on the private
Compose network. There is no automatic ACME certificate issuance or public proxy
startup. Run exactly **one API replica and one worker**. The application rejects
other production worker counts; external process managers and Compose scaling
must not create multiple API processes. HTTP rate-limit counters are bounded but
process-local and reset on restart. Redis is not wired into the current limiter.
Horizontal scaling requires a qualified shared limiter; the PostgreSQL model-token
budget ledger is separate and does not provide HTTP request rate limiting.
An operator must qualify the existing host reverse proxy, TLS and
trusted-proxy settings separately. The tracked proxy example is under
`deploy/nginx/`; do not apply it blindly.

## Clean installation and migration

Set the required values in a private environment (do not commit the file):
`JARVIS_APP_SECRET` (strong unique random value), `JARVIS_DATABASE_URL`
(the approved PostgreSQL database, typically
`postgresql+psycopg://jarvis:URL_ENCODED_PASSWORD@postgres:5432/jarvis`),
`ZJAVIS_POSTGRES_PASSWORD`, and `ZJAVIS_REDIS_PASSWORD`.
Do not print the resolved configuration containing these values.
Validate with `docker compose -f docker-compose.prod.yml config --quiet`.
The API requires successful Alembic upgrade before it starts, and its
healthcheck uses Python and the database readiness endpoint rather than curl.
Use a separately approved maintenance window and verified backup/restore before
running migrations against an existing database.

PostgreSQL 18 stores cluster data under a version-specific subdirectory of
`/var/lib/postgresql`. Both Compose files now mount that parent directory
using a **new named volume**. A previous `postgres_data` or
`jarvis_postgres_data` volume is not removed, attached or migrated
automatically. It may appear that data is missing when switching configurations
because the new volume is intentionally independent. Do not switch an existing
installation before verifying the old cluster format, backup and restore and
an explicit cutover plan. For rollback, keep the pre-change Compose file and
old volume intact.

The Ollama companion is optional (`--profile ollama`), shares the API network
namespace and listens on literal loopback only; it does not publish a host
port. The model gateway is disabled by default, cloud fallback is disabled and
no model is downloaded automatically. To select an approved cached local model,
set JARVIS_MODEL_GATEWAY_ENABLED=true,
JARVIS_DEFAULT_PROVIDER=ollama, and JARVIS_DEFAULT_MODEL and
JARVIS_OLLAMA_DEFAULT_MODEL to the same exact model ID. Keep bounded mode enabled and
cloud fallback disabled as provided by this Compose file. The optional
companion image is not the CPU-only runtime verified in the isolated
qualification; qualify the actual deployed Ollama version and model before use.

Tracing remains opt-in. Set JARVIS_TRACING_ENABLED=true and
JARVIS_OTLP_ENDPOINT to an approved literal loopback HTTP endpoint in the
API network namespace or an explicitly approved HTTPS endpoint. A plain HTTP
collector service DNS name is rejected. See [tracing](opentelemetry-tracing.md).

No claim of production qualification is made by static Compose validation.
Image pinning, representative deployment, migration rollback, backup/PITR,
monitoring and an authenticated reverse proxy remain qualification gates.
