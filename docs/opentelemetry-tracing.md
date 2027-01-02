# OpenTelemetry HTTP tracing

The application-owned HTTP request tracing provider is disabled by default.
It is initialized and closed within the API lifespan; it does not replace the
process-global provider. Do not assume full distributed model, tool, database,
or downstream tracing coverage.

## Configuration

Set the following only when an approved collector is available:

```bash
export JARVIS_TRACING_ENABLED=true
export JARVIS_OTLP_ENDPOINT=http://127.0.0.1:4318/v1/traces
```

Plain HTTP is limited to literal 127.0.0.1 or ::1 in the API's own network
namespace. In Docker a collector on another container's DNS name requires an
approved HTTPS endpoint. Userinfo, query strings and fragments are rejected;
the URL must include a path. The application disables ambient proxy settings
and redirects for the exporter. Do not add collector credentials to this URL.

The production Compose API passes the explicitly selected settings and keeps
tracing off by default. It does not deploy a collector. No network egress
should be enabled solely for testing; verify target TLS and downstream
collector behavior separately before rollout.

## Verification and privacy

Use synthetic requests in an isolated runtime. Verify spans and the
server-generated correlation identifier at the receiving collector; avoid raw
client identifiers, URL paths, queries, request bodies, exception text, and
secrets. The bounded batch exporter uses a two-second export timeout and a
256-entry queue. Optional telemetry failures do not stop the API.

The January 2, 2027 core qualification on an isolated host demonstrated six HTTP
OTLP spans, request/log/trace correlation and no raw sensitive fields. This
is not qualification of a production collector or complete distributed traces.
See PR #586 and its exact-revision evidence for the scope and limitations.

Related: src/jarvis/core/tracing.py, tests/unit/test_live_tracing.py,
tests/unit/test_tracing_export.py, docs/compose-production.md.
