# Production model budget ledger

When production model-budget enforcement is enabled, admission commits a
PostgreSQL charge before calling a provider. The database transaction advisory
lock serializes admission and reconciliation across workers and replicas using
the same trusted database. The active window uses database time; conflicting
limit or window settings fail closed until the active window ends. Failed,
cancelled or interrupted requests retain their conservative reserved charge
unless a successful validated provider response is reconciled. Reconciliation
is idempotent and applies to the original window.

Use an explicit supported production configuration. For local CPU-only
bounded Ollama, set `JARVIS_DEFAULT_PROVIDER=ollama`, the same
`JARVIS_DEFAULT_MODEL` and `JARVIS_OLLAMA_DEFAULT_MODEL`, the approved
loopback Ollama endpoint and bounded mode. Keep cloud fallback disabled unless
separately authorized. Budget-enabled production routes without a verified
maximum token bound are rejected rather than dispatched. Bounded Ollama
precharges its entire maximum context plus prediction budget, not an uncertain
tokenizer estimate. Local synthetic echo is the only other supported budget
route. The development-only process ledger is not a production alternative.

Migration `0007_model_budget_ledger` must be applied by the normal migration
job before use. A missing/unreachable ledger fails before provider dispatch.
All production replicas must use the same PostgreSQL and consistent trusted
configuration; never create one independent budget database per replica.
A rollback below 0007 requires disabling admission and preserving the ledger
data by an approved backup/restore plan, not silently dropping in-flight
reservation history.

Monitor admission denial rates, database timeout, and reservation/window row
counts. Historical windows and reservations are retained for audit; establish
an approved retention plan and tested maintenance procedure before removing
history, and never remove active-window charges. No automatic production
deletion is enabled by this implementation. Exact provider token guarantees
beyond bounded Ollama are not claimed.
