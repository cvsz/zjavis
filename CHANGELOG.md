# Changelog

All notable changes to this template are documented here.

The format follows Keep a Changelog conventions; generated projects should adopt an explicit versioning policy appropriate to their product.

## [Unreleased]

### Added

- Enterprise production hardening review: comprehensive deep audit of all source code, architecture, security controls, and configuration (see Final-Report.md); all quality gates verified passing (build, ruff, mypy, shellcheck, validate_repo, bandit with 0 actual findings, 480 tests).
- Full independent review and release cycle executed: deep source-code audit, static analysis (ruff, mypy, shellcheck, bandit), test suite (495 tests), Docker build, signed GPG commit, PR creation, independent review by `policedbc`, and merge to `main` via `gh pr merge --merge --delete-branch` with branch protection respected.
- Final-Report.md synchronized to current verified main state (HEAD cec87f3 / PR #472 merged): updated header head-commit, origin/main, latest merged PR, merge commit SHA, audit date, Sections 7, 15, 17, 18, 19, 20, and 22 to reflect PR #472 merge.

- Safe project identity bootstrap with explicit dry-run/apply and idempotence tests.
- Generated README/ABOUT templates and startup/profile documentation.
- CI bootstrap test coverage and fail-closed Makefile placeholders.
- ZEAZ cross-agent engineering execution framework.
- Claude Code and OpenCode adapters.
- Reusable AI guides, playbooks, prompts, skills, component manifests, and plugin-source manifests.
- ECC OSS CLI install configuration with explicit separation from hosted ECC App evidence.
- Repository structure and local Markdown-link validator.
- GitHub administration automation with dry-run, explicit apply, and read-back verification.
- Repository rollout guidance for applying the baseline safely to existing repositories.

### Changed

- Reorganized reusable AI documentation into `guides/`, `playbooks/`, and `prompts/`.
- Pinned baseline first-party GitHub Actions to immutable commit SHAs.
- Expanded CODEOWNERS coverage for repository policy, AI, ECC, skills, components, and plugin manifests.
- Clarified that release-note configuration is not an artifact-publishing workflow.
- Documented branch/security administration as an explicit evidence gate rather than a documentation-only checklist.
- Stopped tracking the `.coverage` binary test artifact and added it to `.gitignore` (PR #365, commit 59120c7); file retained on disk, only git tracking removed.

### Fixed

- Corrected generated README link validation so template links are resolved from their generated root location.
- Removed stale wording that could imply green CI or configuration files alone establish production readiness.
- Hardened `tests/unit/test_tracing_export.py`: deadlock-free OTLP test server shutdown (`_OTLPServer`), mock `tracing._is_tracing_enabled()` instead of the shared `jarvis.core.config.settings` singleton, and an autouse fixture resetting tracing module globals/OpenTelemetry provider after each test to preserve test-suite isolation.
- `src/jarvis/engineering/analysis.py`: replaced bare `pass` in `except OSError` handler with `logger.debug()` so skipped file line counts are observable instead of silently swallowed.

### Security

- Added fail-closed repository-administration verification.
- Added protected-branch controls for required reviews/checks, conversation resolution, force-push prevention, and deletion prevention.
- Added documented verification for Dependabot, private vulnerability reporting, secret scanning/push protection, and least-privilege Actions permissions where supported.
- Added `require_policy()` defense-in-depth authorization to read-only GET endpoints in `api/models.py` (list providers, models, routes, usage) and `api/audit.py` (list audit events), requiring `Permission.READ` in addition to authentication (PR #232, commit 8817a4a).
- Pinned `github/codeql-action/init` and `github/codeql-action/analyze` to immutable commit SHA `1bd86f2fdb4b86187fa4059f16f31a3202acc9ea` (v4.39.4) in `.github/workflows/codeql.yml` (PR #283), replacing floating `@v4` tags to prevent supply-chain retargeting of the security scanning action. Both actions pinned to the same SHA to satisfy CodeQL version-consistency requirements.
