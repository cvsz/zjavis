# Approval action binding and consumption

Approval requests require `deployment.request`. Grant and deny require a
distinct principal holding `deployment.approve` in the same active tenant.
The decision route itself is not execution of the consequential action and
does not recursively require another approval. The execution gate remains
in force. Production and staging administrators must explicitly provision
the new permission only to authorized approvers; never assign it to a
requester or grant it implicitly. Development-only convenience role behavior
remains separate from production role provisioning.

Migration `0006_approval_action_digest` adds a nullable SHA-256 digest column.
The digest covers a version marker, task id, tenant, owner, agent id, task
type, risk classification, and idempotency key. Existing unbound approval
records are deliberately not backfilled: they cannot authorize execution,
and operators must request and independently approve a fresh action.
Changing any bound field invalidates the previous grant.

Before higher-risk task execution, the runtime consumes all current valid
grants for the same action in one transaction, using a task row lock on
PostgreSQL. A consumed action cannot be authorized repeatedly by duplicate
grants. The response schema remains unchanged; the state value `consumed`
represents an admission consumed before execution, **not** proof of successful
execution. A crash after consumption fails closed rather than silently
replaying the action. The requester may inspect their own approval;
a scoped approver may inspect tenant approvals.

This change needs isolated PostgreSQL migration and concurrent transaction
qualification before production acceptance. It does not constitute exact-once
external side-effect execution: orchestration retries, external effects,
post-admission parameter mutations, cancellation and crash recovery require
a separate transactional execution protocol. The digest covers persisted
task fields, not the full external tool payload or mutable agent configuration.
Downgrade removes the digest; do not roll back to an older binary and re-enable
execution without a reviewed migration and invalidation of unsafe approvals.
