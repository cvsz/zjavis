#!/usr/bin/env bash
# Metadata-only reporting: never fetch/checkout a selected revision or run its code.
set -euo pipefail

pr_number="${PR_NUMBER:-}"
expected_sha="${EXPECTED_SHA:-}"
repo="${GITHUB_REPOSITORY:-}"

if ! [[ "$pr_number" =~ ^[1-9][0-9]{0,9}$ ]]; then
  echo "::error::Invalid PR number"
  exit 1
fi
if ! [[ "$repo" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]]; then
  echo "::error::Invalid repository identifier"
  exit 1
fi
if [[ -n "$expected_sha" ]] && ! [[ "$expected_sha" =~ ^[0-9a-f]{40}$ ]]; then
  echo "::error::Expected SHA must be a full lowercase commit SHA"
  exit 1
fi

metadata="$(gh api --method GET "repos/$repo/pulls/$pr_number" \
  --jq '[.number, .state, .head.sha, .base.sha] | @tsv')"
IFS=$'\t' read -r number state head_sha base_sha <<< "$metadata"
if [[ "$number" != "$pr_number" ]] || ! [[ "$state" =~ ^(open|closed)$ ]] ||
  ! [[ "$head_sha" =~ ^[0-9a-f]{40}$ ]] || ! [[ "$base_sha" =~ ^[0-9a-f]{40}$ ]]; then
  echo "::error::Unexpected PR metadata response"
  exit 1
fi
if [[ -n "$expected_sha" && "$head_sha" != "$expected_sha" ]]; then
  echo "::error::Selected PR head differs from expected SHA"
  exit 1
fi

{
  printf 'Metadata only: PR #%s (%s)\n' "$number" "$state"
  printf 'Head: %s\nBase: %s\n' "$head_sha" "$base_sha"
  printf 'Selected PR code was not checked out or executed.\n'
} >> "$GITHUB_STEP_SUMMARY"
