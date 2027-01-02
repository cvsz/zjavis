# Task metadata admission and risk floor

The explicit `task.request` capability permits creating queued task metadata
and editing a user's own queued or blocked task in their active tenant.
It does not authorize model/tool execution, deployments, destructive task
deletion, or granting approvals. Production/staging administrators must
explicitly provision this capability for intended requesters; an authenticated
user is not automatically entitled to request tasks in those environments.

Task request/response fields remain unchanged. Free-form task names are not
trusted risk classifiers. Outside development, caller-supplied low and default
low classifications are persisted as medium. Higher classifications are not
lowered. The runtime applies the same floor to existing tasks recorded as low,
so old records cannot bypass approval. Unknown legacy classification is
treated conservatively as critical, not as a safe task.

Edits lock the task row on PostgreSQL, reject non-queued/non-blocked states,
and reject edits after a task approval has been consumed. The approval digest
invalidates prior grants when action-defining fields change, requiring another
independent grant before execution. A consumed task must go through an explicit
recovery workflow or a new approved task, not an in-place metadata edit.

Destructive deletion remains approval-required and the execution policy is
unchanged. The conservative floor is not a natural-language classifier or a
proof that a task is safe. PostgreSQL concurrent update/consume behavior and
downstream tool execution, retries, cancellation and exactly-once external
effect semantics still require separate qualification.
