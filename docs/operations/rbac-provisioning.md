# Production RBAC provisioning

The login request remains username/password. Because the current login has no
organization selector, duplicate usernames across organizations are rejected
with the same generic authentication failure as unknown credentials. The
implicit tenant lookup rejects an inactive tenant or an ambiguous organization
tenant set rather than choosing one arbitrarily. Explicit tenant permission
resolution validates that the tenant is active and belongs to the user's
organization.

For production and staging, administrators must provision the organization,
user, active tenant, declared permission records, role, role-permission grants,
and tenant-scoped user-role binding through an authorized, audited deployment
or administrative process before use. Grant only the specific permissions
required for that user's duties. Permission reads do not create tenants, roles,
permissions or bindings. An unbound user receives no role-derived permissions.
Revoking a binding or permission is not reversed by subsequent reads. The
legacy broad automatic default role remains a development-only convenience;
do not configure a deployed service in development mode.

Before rollout, audit **existing** default-role bindings and grants: prior
versions may already have persisted overly broad permissions. This change
does not guess which existing grants to revoke or change production records.
Replace them with explicitly approved least-privilege roles before declaring
production authorization qualified. Do not seed drill data or grant all
permissions as a production bootstrap.

A complete multi-tenant deployment needs an explicit tenant selection and
membership policy, and separate requester/approver permissions with an
execution-bound approval record. This narrow change rejects ambiguous
implicit tenant selection and preserves existing API request/response models;
it does not implement those larger policy or migration changes. Existing
sessions, role assignments, and approval state require independent
qualification before rollout.

Generic protected resource retrieval and memory search require the explicit
`system.read` permission, in addition to existing tenant/owner restrictions.
This includes conversation, memory, task, agent, approval and enabled device
read endpoints. Approval review additionally requires the separate approver
capability to view other requesters' approvals within the tenant. Login,
logout, current-session profile, health and non-sensitive settings remain
available according to their existing authentication or public-read contracts.

Conversation creation, message creation, chat and streaming chat require
`database.mutate` because they persist records; chat can additionally consume
the configured model budget. A role with only `system.read` cannot perform
these writes or invoke model inference through the conversation API. Existing
production role assignments must explicitly grant the appropriate established
permissions; no new permission identifiers, schema changes or automatic
role grants are introduced by this correction.

In production, conversation chat rejects a disabled model gateway before
persisting user messages or admitting model usage. External smart-environment
providers (including MQTT) are not qualified for deployment and are rejected
before discovery, state reads or state changes, even when the feature flag
is enabled. Only the side-effect-free local placeholder is admitted outside
development; do not enable physical device control without a separately
qualified device-ownership and action-bound approval protocol. Development
provider behavior is unchanged.

Voice and vision remain disabled by default. Outside development, only
the exact local placeholder providers are admitted. Azure, Google, AWS,
NVIDIA and OpenAI media adapters are not qualified for deployment and are
rejected before decoding or forwarding user media to a provider, independently
of the model gateway cloud-fallback flag. No cloud media service is enabled
or purchased by this correction. Disabled defaults and development provider
behavior remain unchanged; local placeholders do not imply a qualified local
STT/TTS/vision implementation.
