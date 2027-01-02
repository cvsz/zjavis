# Session refresh and revocation

Login continues returning `access_token`, `refresh_token` and `token_type`.
The additive `POST /api/v1/auth/refresh` endpoint accepts a JSON object with
`refresh_token` and returns the same token response shape. Both responses
are marked non-cacheable. Send credentials only through the trusted
authenticated transport; never put them in URLs, logs or repository files.

The service generates the refresh credential from 32 bytes of cryptographic
randomness and persists only its SHA-256 hash. New sessions have an absolute
refresh lifetime configured by `JARVIS_REFRESH_TOKEN_EXPIRE_DAYS` (default 7,
valid 1–30). Refresh rotates both credentials under a session row lock and
a conditional database update on the old hash; expiry does not extend the
absolute lifetime. A stale/replayed/revoked/expired token receives a generic
401. The previous access token ceases to authorize resources when the new
access hash is persisted. A client must serialize refreshes and atomically
replace the pair; if a rotation response is lost, re-authenticate rather
than trying to replay the consumed credential.

New signed access tokens include a session identifier. A still-valid signed
prior access token can revoke its own session family even if refresh already
rotated the access hash. It cannot authorize application resources. Logout
atomically clears the refresh grant, marks the session revoked, and leaves
other sessions unaffected. Legacy access-only sessions retain their legacy
logout behavior until they expire; their previously issued but unpersisted
refresh strings are unusable and require re-login. Disabled users and
inactive or foreign tenants cannot refresh a session.

Migration `0008_session_refresh_rotation` adds nullable refresh hash and
absolute-expiry columns plus a unique hash constraint. No legacy refresh
strings can be recovered, and there is no backfill. This migration follows `0007_model_budget_ledger` in the integrated graph.
Verify one head and actual upgrade/rollback parity before production rollout. The dashboard deliberately continues using its existing
access-token-only client workflow; no persistent browser refresh credential
storage or auto-refresh is introduced here.

Production database concurrency/rollback and migration qualification are
required before release. The conditional update rejects replay but does not
audit or automatically revoke the entire family on attempted use of a
previously consumed refresh string; no historical raw or hashed credential
history is retained. If credential compromise is suspected, revoke the
affected session or require re-authentication. An already expired access
token cannot sign out by itself; a valid client may rotate first and revoke
the resulting session.
