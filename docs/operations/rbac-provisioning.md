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
