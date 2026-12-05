# OpenTelemetry Distributed Tracing — JARVIS

This document describes how to configure and use OpenTelemetry distributed
tracing in JARVIS, per blueprint §17.2 (trace and correlation propagation).

## Overview

JARVIS emits OpenTelemetry spans for:

- API requests (HTTP method, endpoint, status code, duration)
- Model gateway calls (provider, model, task type, duration, tokens)
- Agent executions (agent name, state, duration)
- Tool calls (tool name, outcome, duration)
- Approval workflows (approval state)

Trace and correlation identifiers are propagated across API requests,
model calls, agent executions, tool calls, events, database operations,
and approval workflows. Secrets, raw credentials, and unnecessary private
content are **never** recorded in telemetry (see `_is_secret_key()` in
`src/jarvis/core/tracing.py`).

## Configuration

Tracing is disabled by default. Enable it with:

```bash
export JARVIS_TRACING_ENABLED=true
export JARVIS_OTLP_ENDPOINT=http://otel-collector:4318/v1/traces
```

| Variable | Default | Description |
|----------|---------|-------------|
| `JARVIS_TRACING_ENABLED` | `false` | Enable OpenTelemetry distributed tracing |
| `JARVIS_OTLP_ENDPOINT` | (unset) | OTLP HTTP trace export endpoint |

When tracing is disabled or OpenTelemetry is not installed, a no-op
tracer is used so the application starts and runs without observability
infrastructure.

### Docker Compose

Add an OpenTelemetry Collector to `docker-compose.yml`:

```yaml
services:
  otel-collector:
    image: otel/opentelemetry-collector-contrib:0.100.0
    command: ["--config=/etc/otel-collector-config.yaml"]
    ports:
      - "4318:4318"
    volumes:
      - ./deploy/otel-collector-config.yaml:/etc/otel-collector-config.yaml
```

Then set `JARVIS_TRACING_ENABLED=true` and
`JARVIS_OTLP_ENDPOINT=http://otel-collector:4318/v1/traces` on the
`jarvis` service.

### Kubernetes

Add to the `jarvis-config` ConfigMap in `deploy/k8s/base/configmap.yaml`:

```yaml
data:
  JARVIS_TRACING_ENABLED: "true"
  JARVIS_OTLP_ENDPOINT: "http://otel-collector.monitoring.svc.cluster.local:4318/v1/traces"
```

## Usage in Code

```python
from jarvis.core.tracing import start_span, tracer

# Start a span with attributes (never include secrets)
with start_span("model.completion", attributes={"provider": "local", "model": "local-model"}):
    result = await gateway.complete(...)

# Or use the tracer directly
with tracer.start_as_current_span("agent.execution") as span:
    span.set_attribute("agent_name", "researcher")
    await agent.execute(...)
```

## Verification

1. Start the API with tracing enabled:
   ```bash
   JARVIS_TRACING_ENABLED=true \
   JARVIS_OTLP_ENDPOINT=http://localhost:4318/v1/traces \
   PYTHONPATH=src python3 -m uvicorn jarvis.api.main:create_app --factory
   ```

2. Make a few API requests to generate spans.

3. Verify spans appear in your OpenTelemetry Collector / backend.

4. Run the tracing unit tests:
   ```bash
   PYTHONPATH=src python3 -m pytest tests/unit/test_tracing_export.py -v
   ```

## Security

- Span attributes are filtered: any key containing `password`, `token`,
  `api_key`, `authorization`, `credential`, `secret`, `session`, `cookie`,
  `jwt`, `refresh_token`, or `access_token` is skipped.
- Trace context (trace_id, span_id) is safe to log; it contains no
  user data.
- Never include user conversations, message content, or PII in span
  attributes.

## Related Documents

- `src/jarvis/core/tracing.py` — Tracing implementation
- `src/jarvis/core/metrics.py` — Prometheus metrics (complement to tracing)
- `deploy/alerting/prometheus_rules.yml` — Alerting rules
- `javis-blueprint.md` §17 — Observability and Operations
